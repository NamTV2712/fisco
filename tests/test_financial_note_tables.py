from decimal import Decimal

from src.ingestion.financial_note_tables import read_note_tables
from src.ingestion.segment_note_tables import _layout_rows, read_segment_note_tables


def test_financial_note_preserves_comparative_columns_and_signed_values() -> None:
    text = "\n".join((
        "Debt securities",
        "                                  June 30, 2023             December 31, 2022",
        "                                                      (In thousands)",
        "Short-term investments:",
        "    Corporate debt                        $   82                   $   90",
        "    Agency securities                         (2)                       20",
        "Short-term investments                        80                      110",
    ))
    table, = read_note_tables("EXAMPLE_2023Q2_10Q", 5, text)
    current = table.cell_record(table.rows[1], 0)
    previous = table.cell_record(table.rows[1], 1)
    assert current["decimal_value"] == "-2"
    assert current["printed_value"] == "(2)"
    assert current["period_end"] == "2023-06-30"
    assert previous["decimal_value"] == "20"
    assert previous["period_end"] == "2022-12-31"
    assert current["cell_id"] != previous["cell_id"]
    assert current["scale"] == "thousands"
    assert not read_note_tables("EXAMPLE_2023Q2_10Q", 5, text.rsplit("\n", 1)[0])
    assert not read_note_tables("EXAMPLE_2023Q2_10Q", 5, text.replace("2022", "2023").replace("December 31", "June 30"))


def test_restructuring_rollforward_binds_amount_to_closing_balance_and_scale() -> None:
    text = "\n".join((
        "An analysis of the restructuring plan liability is as follows:",
        "                                                       Fixed Asset                        Restructuring Total",
        "($ in millions)                      Employee Costs   Related Costs     Other Costs       Costs",
        "Liability balance at June 30, 2022    $  60            $   3             $   7             $  70",
        "Cash paid                               (20)              (1)               (2)              (23)",
        "Liability balance at December 31, 2022 $ 40            $   2             $   5             $  47",
    ))
    opening, closing = read_note_tables("ANOTHER_2023Q2_10Q", 3, text)
    assert closing.columns[0].end > opening.columns[0].end
    assert closing.columns[0].measure == "Employee Costs"
    assert closing.rows[0].cells[0].value == Decimal(40)
    assert closing.rows[0].cells[3].value == Decimal(47)
    assert closing.scale == "millions"
    assert not read_note_tables("ANOTHER_2023Q2_10Q", 3, text.replace("Employee Costs", "Unclear"))


def test_quarter_and_ytd_use_distinct_physical_columns() -> None:
    note = "\n".join((
        "B. Geographic Information",
        "                                    Three Months Ended                    Six Months Ended",
        "(millions)                          2024         2023         Change      2024         2023         Change",
        "North                         $       15           35           (57)        90          100           (10)",
        "South                                 42           60           (30)        85          200           (57)",
        "Revenues                              57           95           (40)       175          300           (42)",
    ))
    table, = read_segment_note_tables("EXAMPLE_2024Q2_10Q", 7, note)
    assert table.columns[0].basis == "quarter"
    assert table.columns[3].basis == "ytd"
    assert table.rows[0].cells[0].value == Decimal(15)
    assert table.rows[0].cells[3].value == Decimal(90)
    assert table.rows[-1].label == "Revenues"
    assert not read_segment_note_tables("EXAMPLE_2024Q2_10Q", 7, note.replace("Six Months Ended", ""))


def test_sparse_adjustment_stays_in_its_printed_column() -> None:
    rows = _layout_rows([
        "Net income                             400             200             800             600",
        "Depreciation                          (100)                                           (60)",
        "Reported                               300             200             800             540",
    ], page=4, start=0, width=4)
    assert [cell.value for cell in rows[1].cells] == [Decimal(-100), None, None, Decimal(-60)]
