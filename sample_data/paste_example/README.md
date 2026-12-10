# Paste-Table Example (fictional data)

Two small vendor-payment tables in **tab-separated** form, the format Excel and Google Sheets put on the clipboard. Every vendor, ID and amount is invented.

| File | Use as |
|---|---|
| `source_payments.tsv` | Source Dataset |
| `comparison_payments.tsv` | Comparison Dataset |

## Try it

1. Open a file in a text editor (or open it in Excel / Google Sheets), select everything, and copy it.
2. In DeltaAnalysis, set the dataset to **Paste table**, keep **Tab-separated**, and paste. Repeat for the other dataset, or upload one side and paste the other.
3. Step 3: keep header row 1. Step 4: match key **PaymentID** on both sides.
4. Step 5: compare `Vendor`, `Amount`, `PaidDate`, `Note`. Under Advanced Comparison Settings, set `Amount` to numeric and `PaidDate` to date.
5. Run the analysis.

## What it exercises

| Record | Feature | Expected result |
|---|---|---|
| `000101` | Leading zeros, empty `Note` cell | Matched, no difference. The ID stays `000101`. |
| `000102` | Comma inside a value (`Sample Freight, Ltd.`), quoted two-line note, amount change | Changed: Amount 3,480.25 → 3,395.25 |
| `000103` | Source only | Source Only |
| `000104` | Empty note vs `Disputed` | Changed: Note |
| `000105` | Comparison only | Comparison Only |

Expected totals: 4 source and 4 comparison records, 3 matched, 1 source only, 1 comparison only, 2 changed. These figures are asserted by `tests/test_paste_input.py::test_synthetic_paste_example_expected_results`.

Because the paste defaults to **Partial selection**, the dashboard and the workbook state that the results cover only the pasted records. Choose **Complete dataset** only when the paste contains every record.
