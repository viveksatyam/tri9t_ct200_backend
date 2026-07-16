# CT-200 Backend Approach and Decision Log

## Scope and current evidence limitation

The implementation covers the requested backend, versioning, selection, LLM validation, traceability, and staleness flow. The official CT-200 v1/v2 source PDFs were not supplied while this repository was produced, so PDF-specific observations below come from the included demo documents and the assignment specification. Before submission, I would run the same inspection and validation process against the official files and replace any demo-only observations. I would not claim the parser is correct for the official manuals until that pass is complete.

## Architecture

### Relational store: SQLite through SQLAlchemy

- `Document` represents one manual across time.
- `DocumentVersion` is an immutable ingestion event and retains source filename/hash and its extraction report.
- `LogicalNode` is the stable identity of a section across versions.
- `NodeVersion` is the exact node representation in one document version. It retains heading, level, parent, body, path, page range, content hash, and prior-version change metadata.
- `Selection` and `SelectionItem` pin exact node IDs, version IDs, content hashes, headings, and full text snapshots.

The snapshots are intentional. Even if a parser bug is fixed later or an old relational row is accidentally modified, the selection still records what generation actually used.

### Generated-output store: immutable JSON files

Each generation is stored as a separate JSON document with an atomic index for selection, node/logical-node, and input fingerprint lookup. This is justified for the assignment because the output is naturally document-shaped and local concurrency is low. It also demonstrates a separate NoSQL-style persistence boundary without requiring an external service for review.

The first production limitation is concurrent writing and transactional consistency. I would replace this layer with MongoDB and add a unique index on the fingerprint.

## PDF/OCR and document parsing approach

The parser uses a hybrid strategy:

1. Open the PDF with PyMuPDF.
2. Extract positioned spans, font size, font style, bounding boxes, and page dimensions.
3. Detect table regions with PyMuPDF table detection, suppress duplicate underlying cell text, and preserve rows using pipe-delimited text.
4. Detect repeated top/bottom lines across pages and remove them. Variable page-number-only footers are separately recognized.
5. If a page has fewer than the configured number of text characters, render it and run Tesseract OCR.
6. Feed normalized lines into a hierarchy classifier.
7. Emit an extraction report with page methods, removed headers/footers, image count, coverage ratio, empty subsections, hierarchy corrections, and OCR failures.

I selected this instead of OCR-only extraction because OCR loses reliable font/style metadata on digitally generated pages, while font and geometry are strong hierarchy signals. OCR remains necessary for scanned or image-only pages. The system exposes which method was used per page.

## Hierarchy reconstruction

Heading detection combines:

- Numeric prefixes such as `2`, `2.1`, and `2.1.3`
- Appendix/chapter/section labels
- Relative font size
- Bold style
- Short all-caps or title-style lines
- Negative rules for bullets, numbered procedural steps, captions, sentences, and table rows

A stack reconstructs parent/child relationships. A new level-2 node is attached to the nearest open level-1 node. When a section jumps from level 1 directly to level 3, the parser normalizes it to level 2 and emits a warning. That is safer than inventing an invisible missing parent.

Duplicate sibling headings receive an occurrence index and separate path component, for example `warning#1` and `warning#2`. They receive different node IDs even when their text is identical.

Wrapped numbered headings are merged when adjacent lines have matching style and geometry. Content before the first recognized heading is retained in a front-matter node instead of being discarded.

## Structural irregularities and edge cases handled

- Repeated headers and footers
- Variable page-number footers
- Multi-line document titles and numbered headings
- Numbered procedure steps that resemble section numbers
- Duplicate headings
- Hierarchy level jumps
- Tables whose cells would otherwise appear as independent text blocks
- Hyphenated line breaks
- Paragraphs continuing across pages
- Captions retained as content instead of sections
- Pages requiring OCR, including explicit warning when OCR dependencies fail
- Empty subsections and low extraction coverage exposed for manual review

## Initial implementation failures and how they were found

The first parser pass produced a clean tree but contained silent structural errors:

1. `1. Sit quietly ...` was interpreted as a level-1 section because the numeric prefix resembled a heading.
2. Table header cells such as `Error Code` and `Meaning` became top-level sections because they were short and bold.
3. `Page 1` and `Page 2` were not considered repeated strings, so one page number leaked into a section body and falsely marked that section as changed in v2.
4. A wrapped title was split into two top-level nodes.

I found these failures by printing the extracted tree, comparing it to rendered PDF pages, checking unexpected node counts and parents, and inspecting the diff for a section that should have been unchanged. The false change showed `Page 2` as the only removed line, which directly identified the footer rule defect.

Changes made:

- Added punctuation/style-aware separation between list items and headings.
- Added table-region extraction and marked table rows as non-heading content.
- Added variable page-number footer removal.
- Allowed slight line-box overlap when merging wrapped headings.
- Added regression tests for duplicate headings, wrapped headings, level jumps, and table handling.
- Added an end-to-end test that requires v1 generation to become stale only after the intended v2 requirement change.

## Validation methodology

### Automated checks

- Parser irregularity unit tests
- Structured LLM schema rejection test
- Full API test for ingest -> search -> selection -> generation -> re-ingest -> stale retrieval
- Assertions that most v2 nodes match existing logical IDs and only the new section creates a new logical node
- Assertions that the stale diff includes the changed `300` and `280` thresholds

### Manual checks for the official PDFs

I would perform the following before submission:

1. Render every PDF page to images.
2. Export a flat node report containing ID, parent, level, pages, heading, body length, and hash.
3. Compare the tree side by side with page renders.
4. Search for all visible headings in the extracted tree.
5. Inspect every parser warning, empty node, level jump, duplicate heading, and page with OCR fallback.
6. Calculate text-line coverage and investigate unexplained omissions.
7. Compare v1 and v2 logical matches, especially moved/renamed sections.
8. Manually verify every changed numeric threshold and safety statement.

A clean-looking JSON tree is not accepted as validation by itself.

## Version matching strategy

Matching is deliberately conservative and scoped to the same logical parent:

1. Exact normalized heading plus duplicate occurrence index.
2. A unique exact normalized heading under the same parent.
3. A high-confidence fuzzy heading match (`>= 0.90`) at the same level, only when the best candidate is clearly better than the next candidate.
4. Otherwise create a new logical node.

The body hash is not used as the primary identity because changed body text must still map to the same logical requirement. Parent context prevents two common headings such as `Cleaning` from being merged across unrelated sections.

### Known matching failures

- A section moved to a different parent is treated as a new logical node.
- Two similar sibling headings renamed in the same version may be ambiguous and become new nodes.
- Reordering duplicate sibling headings can swap occurrence-based identity.
- A large title rewrite can fall below the fuzzy threshold.

I prefer a visible new node/missing old node over a confident but wrong semantic match. In production I would add reviewer-confirmed match overrides and persist matcher confidence/reason.

## Content hashing and change detection

The hash covers normalized heading plus normalized body text. It ignores whitespace variation but treats wording, numeric, and heading changes as changes. Node changes are reported with a short unified diff.

This intentionally treats a one-word editorial change and a pressure threshold change as equally `changed`. The diff allows a human to see severity, but the system does not claim to understand regulatory impact. A production extension could classify changes as numeric/safety/editorial using deterministic rules plus reviewed semantic analysis; it should never suppress staleness solely because a model calls a change minor.

## Selection semantics

A selection contains exact node/version pairs and immutable snapshots. Re-ingesting v2 never rewrites a v1 selection. Generations reconstruct prompt text from those snapshots, not from latest nodes.

Selections are restricted to one document but may contain nodes from different versions. That permits explicit comparison use cases while avoiding accidental cross-document prompts.

## LLM prompt and validation strategy

The prompt:

- Assigns a medical-device QA role.
- Forbids unsupported behavior and invented thresholds.
- Includes node IDs, headings, content hashes, and exact text.
- Requests three to five executable ideas covering normal, boundary/safety, and negative behavior when supported.
- Includes the Pydantic-generated JSON schema.

The response pipeline:

1. Request JSON-object mode from an OpenAI-compatible provider.
2. Strip an optional code fence or recover the first complete JSON object.
3. Validate the full structure with Pydantic.
4. Validate every returned source node ID against the selection.
5. Retry with the validation error included in a repair instruction.
6. If all attempts fail, save a failed immutable generation record and return HTTP 502 instead of partial test cases.

Malformed output is therefore visible and auditable. The system never stores malformed text as if it were approved test cases.

## Same-selection generation policy

A fingerprint includes the selection ID, exact source snapshots, provider, model, and prompt version. The same request returns the existing successful generation unless `force_regenerate=true`.

Reasoning: accidental repeats should not create cost or contradictory test sets. Intentional variation remains possible and produces a separate immutable record.

## Staleness and impact detection

Every generation stores the exact source node ID, logical node ID, version ID, heading, and content hash. At retrieval time, the system finds the latest node for each logical node:

- Same hash -> `unchanged`
- Different hash -> `changed` plus diff
- Logical node absent -> `missing`

The generation-level `stale` flag is true when any source is changed or missing. This is available when retrieving by generation, selection, or node.

Limits:

- Hash comparison detects textual change, not clinical significance.
- A parser correction can change hashes even when the visible source did not.
- A wrong logical-node match can create a false unchanged or false changed result.
- Deleted and moved nodes are indistinguishable without stronger matching/reviewer input.

## API behavior for unsupported or bad input

- Non-PDF or invalid PDF header: HTTP 400
- Duplicate document version label: HTTP 409
- PDF with no reconstructed nodes: ingestion failure with extraction/OCR guidance
- Unknown selection node: HTTP 400
- Missing selection/generation: HTTP 404
- Repeated successful generation: existing record returned
- Persistently malformed LLM output: failed audit record plus HTTP 502
- Unsupported structure: retained as text when possible and surfaced in extraction warnings

## Decision log

### 1. What is most likely to silently give wrong results without erroring? How would I catch it?

Hierarchy reconstruction and cross-version logical-node matching are the highest risks because both can produce valid-looking data with incorrect parentage or identity. I catch this with page-render/tree comparison, extraction warnings, duplicate/level-jump reports, node-count and parent assertions, and a reviewed v1-v2 match report rather than trusting successful ingestion.

### 2. Where did I choose simplicity over correctness because of time, and what breaks first in production?

I used a local JSON document store with an atomic index instead of MongoDB and a conservative parent-scoped matcher instead of reviewer-assisted semantic alignment. Concurrent generation writes and sections moved across parents are the first things likely to fail or require manual correction in production.

### 3. Name one input not handled and what happens when the system sees it.

A scanned page containing a complex multi-column table with merged cells is not reliably reconstructed. OCR returns reading-order lines when possible, the extraction report marks OCR usage and low-confidence/unsupported cases, and the content remains reviewable rather than being silently asserted as a correct table hierarchy.

## What I would do with more time

- Validate and tune against the official CT-200 PDFs and add golden-tree fixtures.
- Add a visual extraction review report with page thumbnails and node bounding boxes.
- Add reviewer-confirmed logical-node match overrides.
- Persist matcher reason/confidence and parser line provenance.
- Use MongoDB with unique indexes and transactions for generation records.
- Add provider-specific constrained decoding/function calling.
- Add deterministic numeric-change classification without weakening the binary stale flag.
- Add property-based parser tests and corrupted/scanned PDF fixtures.
