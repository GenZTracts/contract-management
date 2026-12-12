# The 100-contract test

One hundred made-up contracts (every name, amount and date is invented) as real PDFs: plain
text, two columns, tables, letterheads, long ones with boilerplate and a repeated footer,
and 20 scans of four qualities (clean, skewed, noisy, poor). `key.json` holds what each
contract really says: `null` means the contract does not state it, so the reader must
leave it blank; `"NA"` means either answer is fine and it is not scored.

60 of the contracts (`dev` in key.json) were used to improve the reader; 40 (`test`) were
held back and scored before any change. `tests/test_reader_battle.py` reads all 100 and
fails on any wrong answer that is not in its short list of known ones.

To add a contract: put the PDF in `pdfs/`, add its entry to `key.json` (never copy real
contract text here), and run the test. A wrong answer is worse than a blank one.
