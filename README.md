# BUSY Accounting MCP server (read only)

Lets Claude, or any MCP client, answer questions from BUSY's books: ledgers, trial balance, P&L, balance sheet,
outstandings, stock, GST and audit checks. It cannot add, change or delete anything in BUSY.

Not affiliated with Busy Infotech. BUSY does not publish its table layout. The layout used here comes from public
integration projects, so run `verify` and compare with BUSY's own trial balance before relying on any figure.

## Install (Windows)

1. Install Python 3.11 or newer from python.org.
2. Unzip this folder somewhere permanent and run `install.bat`. It tests itself on made-up data and prints a settings block.
3. In Claude Desktop open Settings > Developer > Edit Config, paste the block, and fill in one of the setups below.
4. Quit Claude Desktop fully and reopen it. Ask: "List my BUSY companies".

To check the connection outside Claude, set the same variables in a Command Prompt and run:

    .venv\Scripts\python -m busy_ledger_mcp doctor
    .venv\Scripts\python -m busy_ledger_mcp verify --company COMP0001 --fy 2026

## Pick a connection

| Your BUSY | `BUSY_MODE` | Also set |
|---|---|---|
| Access files (`.bds`), the usual single-PC or shared-folder setup | `access` | `BUSY_DATA_DIR`, `BUSY_DB_PASSWORD` |
| SQL Server (client-server) edition | `sqlserver` | `BUSY_SQL_SERVER`, `BUSY_SQL_USER`, `BUSY_SQL_PASSWORD` |
| BUSY's web server is on (port 981) | `webservice` | `BUSY_WS_URL`, `BUSY_WS_USER`, `BUSY_WS_PASSWORD`, `BUSY_COMPANY`, `BUSY_FY`, `BUSY_WS_DIALECT` |
| Through BUSY's own component | `com` | `BUSY_PATH`, `BUSY_DATA_DIR` (or the SQL settings with `BUSY_COMPANY` and `BUSY_FY`) |

**Access.** `BUSY_DATA_DIR` is the folder that holds `COMP0001` and so on (BUSY: Company > Set Data Directory). For a
mapped drive use the `\\server\share` path if the letter does not work. The `.bds` files have a database password that is
not your BUSY login; ask BUSY support or your dealer for it. You also need Microsoft Access Database Engine 2016
Redistributable in the same 32/64-bit version as Python.

**SQL Server.** Create a login that can only read with `sql/readonly-login.sql`. Leave the user blank for Windows login.

**Web service.** `BUSY_WS_DIALECT` is `access` or `tsql`, whichever edition is running. It reads only the company BUSY's
server has open. Traffic is unencrypted, so keep it inside the office network. The request format was not published by
BUSY either; treat this route as experimental.

**Component.** Needs BUSY installed on the same PC, 32-bit Python and `pip install pywin32`. Experimental. No `.bds` password is needed.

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
    python -m busy_ledger_mcp --demo      # serve made-up data
