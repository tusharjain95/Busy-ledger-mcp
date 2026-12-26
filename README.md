# BUSY Accounting MCP server (read only)

Lets Claude, or any MCP client, answer questions from BUSY's books: ledgers, trial balance, P&L, balance sheet,
outstandings, stock, GST and audit checks. It cannot add, change or delete anything in BUSY.

Not affiliated with Busy Infotech. BUSY does not publish its table layout. The layout used here comes from public
integration projects, so run `verify` and compare with BUSY's own trial balance before relying on any figure.

## Install (Windows 10 or 11, 64-bit)

1. Quit Claude and ChatGPT fully (right-click their icons near the clock).
2. Download `Install-BUSY-MCP.bat` and double-click it. No administrator rights and no Python needed.
3. Answer its questions: where BUSY's data is and its password. It tests the connection, then adds BUSY to both apps.
4. Open Claude Desktop or the ChatGPT desktop app and ask: "Use BUSY to list my companies".

Windows may warn about a file from the internet: choose More info > Run anyway if you trust this source.

- **Update or change settings:** run the same file again.
- **Uninstall:** in a Command Prompt, run `Install-BUSY-MCP.bat remove`.
- **Where things go:** `%LOCALAPPDATA%\busy-ledger-mcp`. Passwords are encrypted for your Windows user and are not copied into
  Claude's or ChatGPT's settings. Those settings files are backed up before each change.
- **Works in:** Claude Desktop and the ChatGPT desktop app on this PC. Not in the websites or phone apps, which cannot start a
  program on your computer.
- If this repository is private, download the whole project and run the file from inside it.

To check the connection outside the apps:

    "%LOCALAPPDATA%\busy-ledger-mcp\venv\Scripts\python" -m busy_ledger_mcp doctor
    "%LOCALAPPDATA%\busy-ledger-mcp\venv\Scripts\python" -m busy_ledger_mcp verify --company COMP0001 --fy 2026

## Pick a connection

The installer asks about the first two and offers the last if BUSY is installed on the PC. For anything else, set these as Windows environment variables
and run `Install-BUSY-MCP.bat --yes`.

| Your BUSY | `BUSY_MODE` | Also set |
|---|---|---|
| Access files (`.bds`), the usual single-PC or shared-folder setup | `access` | `BUSY_DATA_DIR`, `BUSY_DB_PASSWORD` |
| SQL Server (client-server) edition | `sqlserver` | `BUSY_SQL_SERVER`, `BUSY_SQL_USER`, `BUSY_SQL_PASSWORD` |
| BUSY's web server is on (port 981) | `webservice` | `BUSY_WS_URL`, `BUSY_WS_USER`, `BUSY_WS_PASSWORD`, `BUSY_COMPANY`, `BUSY_FY`, `BUSY_WS_DIALECT` |
| Through BUSY's own component | `com` | `BUSY_PATH`, `BUSY_DATA_DIR` (or the SQL settings with `BUSY_COMPANY` and `BUSY_FY`) |

**Access.** `BUSY_DATA_DIR` is the folder that holds `COMP0001` and so on (BUSY: Company > Set Data Directory). For a
mapped drive use the `\\server\share` path if the letter does not work. The `.bds` files have a database password that is
not your BUSY login; ask BUSY support or your dealer for it. The installer uses 32-bit Python, so the Access driver built into
Windows is enough unless your files are in the newer `.accdb` format.

**SQL Server.** Create a login that can only read with `sql/readonly-login.sql`. Leave the user blank for Windows login.

**Web service.** `BUSY_WS_DIALECT` is `access` or `tsql`, whichever edition is running. It reads only the company BUSY's
server has open. Traffic is unencrypted, so keep it inside the office network. The request format was not published by
BUSY either; treat this route as experimental.

**Component.** Needs BUSY installed on the same PC. Experimental. No `.bds` password is needed.

### Other settings

| Variable | Use |
|---|---|
| `BUSY_COMPANY`, `BUSY_FY` | Defaults, e.g. `COMP0001` and `2026` (for 2026-27) |
| `BUSY_COMPANY_NAMES` | Friendly names: `COMP0001=ABC Traders;COMP0002=XYZ LLP` |
| `BUSY_ALLOWED_COMPANIES` | Only these companies are visible: `COMP0001,COMP0004` |
| `BUSY_NONPOSTING_TYPES` | Voucher types kept out of balances and stock. Default `12,13` (orders) |
| `BUSY_TIMEOUT`, `BUSY_CACHE_SECONDS` | Default 60 each |

## Tools

- **Company:** list_companies, connection_status, company_overview, verify_books
- **Masters:** search_masters, list_masters, account_details, item_details
- **Accounts:** account_ledger, trial_balance, profit_and_loss, balance_sheet, compare_years, check_opening_balances,
  monthly_summary, cash_and_bank, cash_flow_by_head, bank_reconciliation
- **Vouchers:** list_vouchers, get_voucher
- **Parties:** outstanding, party_bills
- **Trade:** trade_analysis, invoice_register
- **Stock:** stock_status, item_ledger, slow_moving_stock
- **Tax:** gst_summary, hsn_summary, check_gstins, tds_tcs_summary
- **Audit:** cash_over_limit, negative_cash_days, voucher_number_gaps, possible_duplicates, unusual_balances,
  edited_vouchers, deleted_records, user_activity
- **Anything else:** list_tables, run_select

Prompts: month_end_review, audit_scan, collections_follow_up, comparative_statements.

## How it stays read only

- No tool writes. Every statement must be a single SELECT, checked again just before it is sent.
- Access files are opened read-only; SQL Server is asked for a read-only connection. A db_datareader login is the real guarantee there.
- `run_select` is parsed and limited to BUSY's own tables and a list of safe functions. `Config` and user tables, which can hold
  portal credentials and logins, are never read.
- Access itself creates a small lock file beside the `.bds` while it is open.

Whatever a tool returns goes to the AI service you use. Check that this fits your duty of confidentiality to clients, and use
`BUSY_ALLOWED_COMPANIES` to limit what is visible.

## Known limits

- Closing stock value is an estimate (average of opening and purchase cost). Pass `closing_stock` for the certified figure.
- Statements follow BUSY's groups, not Schedule III or the ICAI formats.
- GST figures come from ledgers under Duties & Taxes, recognised by name. Reverse charge, blocked credit and exemptions are not separated.
- Unapproved vouchers are included. Batches, serial numbers, order balances, payroll, cost centres and foreign currency are not covered.
- Some voucher type names (for example stock transfer, credit note) are likely but unconfirmed. `verify` lists any it does not know.
- Financial years are taken as April to March.

## Develop

    pip install -e .[dev]
    pytest
    python tests/real_databases.py        # what CI does: every tool on real Access and SQL Server databases
    python -m busy_ledger_mcp --demo      # serve made-up data
