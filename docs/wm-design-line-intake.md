# WM Design LINE intake flow

## Customer entry
- Public add-friend link: https://lin.ee/WAzq2kE
- LINE OA webhook endpoint: https://nong-wm-bot.onrender.com/callback
- The LINE OA Manager screenshot supplied by the owner shows the webhook URL set to this endpoint and Use webhook enabled.
- The deployed service previously returned HTTP 200 for a LINE webhook request. This confirms transport reachability, not successful execution of the new follow handler.

## Follow welcome
The staging branch handles LINE `follow` events with a concise Thai welcome message and prompts the customer to send a work type, quote request, tracking request, or reference image. Follow events do not create a lead or write to any spreadsheet.

## Work brief collection
The assistant prompt guides the conversation to collect only missing details:
- work/service type
- dimensions and unit
- quantity
- installation/delivery location, if relevant
- reference image, logo or copy, if available
- required date
- customer contact details only when needed
- budget only when relevant to material/design choices

The assistant must summarize the brief for customer confirmation and leave price, materials, VAT, payment state, and delivery commitment for admin confirmation. VAT is included only when explicitly requested. Job status must not be used to infer payment status.

## Current persistence limitation
The current application has a legacy single-spreadsheet setting. The staging branch removes the fallback spreadsheet ID and fails closed when no explicit GOOGLE_SHEET_ID is configured, so lead persistence is paused until the approved mapping is implemented. If an ID is configured later, the legacy code may create `LINE_Leads`, `WM_Tasks`, `WM_Task_Events`, and promo tabs in that workbook. Do not point this setting at any of the four owner-approved WM Design workbooks without inspecting each workbook's existing tab/column schema and mapping each data domain explicitly.

The four approved workbooks are:
1. Jobs and profit 2569
2. Customer database and history
3. Income and expenses
4. Sales documents and receipts settings

A safe production integration still requires read-only schema inspection, explicit column mapping, a durable intake record strategy, and a test with a non-production row before enabling writes. No writes to these four workbooks are performed by this staging change.

## Release status
This branch is staging-only. Do not merge or deploy until:
- Python syntax and automated tests pass.
- LINE follow welcome is tested with a new test account.
- All four workbook schemas and target tabs are inspected and mapped.
- The legacy fallback spreadsheet write behavior is disabled or deliberately isolated.
- Admin confirms the test results.
