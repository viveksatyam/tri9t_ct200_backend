from app.services.parser import CT200Parser, ExtractedLine


def line(text: str, *, size: float = 10, bold: bool = False, y: float = 0, page: int = 1, source: str = "pdf-text"):
    return ExtractedLine(
        text=text,
        page_no=page,
        y0=y,
        y1=y + size,
        page_height=800,
        font_size=size,
        bold=bold,
        source=source,
    )


def test_duplicate_sibling_headings_remain_distinct_with_same_parent():
    parsed = CT200Parser().parse_lines(
        [
            line("1 Safety", size=15, bold=True, y=10),
            line("1.1 Warning", size=12, bold=True, y=35),
            line("First warning text.", y=55),
            line("1.1 Warning", size=12, bold=True, y=80),
            line("Second warning text.", y=100),
        ]
    )

    warnings = [node for node in parsed.nodes if node.normalized_heading == "warning"]
    safety = next(node for node in parsed.nodes if node.normalized_heading == "safety")

    assert len(warnings) == 2
    assert warnings[0].temp_id != warnings[1].temp_id
    assert warnings[0].parent_temp_id == safety.temp_id
    assert warnings[1].parent_temp_id == safety.temp_id
    assert {node.occurrence_index for node in warnings} == {1, 2}


def test_wrapped_numbered_heading_is_merged_before_tree_building():
    parsed = CT200Parser().parse_lines(
        [
            line("3 Operating Instructions", size=15, bold=True, y=10),
            line("3.2 Irregular Heartbeat", size=12, bold=True, y=40),
            line("Detection", size=12, bold=True, y=51),
            line("The symbol appears when the documented condition is met.", y=75),
        ]
    )

    headings = [node.heading for node in parsed.nodes]
    assert "3.2 Irregular Heartbeat Detection" in headings
    assert "Detection" not in headings


def test_level_jump_is_exposed_and_normalized_to_nearest_valid_parent():
    parsed = CT200Parser().parse_lines(
        [
            line("1 Safety", size=15, bold=True, y=10),
            line("1.1.1 Pressure Limit", size=12, bold=True, y=40),
            line("Pressure shall remain within the specified limit.", y=60),
        ]
    )

    safety = parsed.nodes[0]
    pressure = parsed.nodes[1]
    assert pressure.level == 2
    assert pressure.parent_temp_id == safety.temp_id
    assert any("Hierarchy jump" in warning for warning in parsed.report["warnings"])


def test_table_rows_are_preserved_as_body_not_misclassified_as_headings():
    parsed = CT200Parser().parse_lines(
        [
            line("6 Error Codes", size=15, bold=True, y=10),
            line("Error Code | Meaning | Required Response", size=8, bold=True, y=40, source="pdf-table"),
            line("E3 | Excess pressure | Auto-deflate", size=8, y=55, source="pdf-table"),
        ]
    )

    assert len(parsed.nodes) == 1
    assert "Error Code | Meaning | Required Response" in parsed.nodes[0].body_text
    assert "E3 | Excess pressure | Auto-deflate" in parsed.nodes[0].body_text
