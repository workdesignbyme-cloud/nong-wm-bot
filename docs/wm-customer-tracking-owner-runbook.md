# WM customer tracking — owner verification runbook (draft only)

**Default/offline:** Keep the production lookup disabled. Do not merge this draft or set a live flag until the owner has verified the data source, row scope, private viewer and identity mapping. Do not share the admin contact/job-matching workbook with the bot. Do not copy payment, profit, slips, phone numbers, LINE IDs, raw job references, or other businesses into the bot's read model.

## Prepare before enablement

1. Confirm the admin registry and the dedicated read model are separate files, owned by the WM administrator, and not shared publicly/domain-wide. Confirm exactly one WM-only tracking tab `WM_TRACKING_READ_MODEL` with columns A:I in this order:
   `business, tracking_id, line_key, phone_key, display_name, production_status, approval, approved_at_utc, valid_until_utc`.
   Keep the grid at 1,002 rows and 9 columns; do not add columns, formulas or other data.
2. Provision a **separate** service identity with Viewer access to the tracking read model alone, and with the Sheets read-only scope. Never grant it editor access, nor access to the admin registry, accounting, MEMOIR or original job/CRM files. An administrator must verify this permission and the exact file before approving the source; the configuration check is not an ACL test.
3. Generate and store a separate high-entropy tracking HMAC secret in the secure deployment configuration; never put it in this repository, a sheet, command history, or a message. Configure exactly one private WM administrator LINE ID through the existing secure settings. Verify the LINE webhook signature, correct channel, and admin identity through synthetic staging checks before exposing live lookups.
4. In staging only, use a dedicated empty synthetic read model and fake identities, unrelated to the real files. The in-process challenge/session/rate-limiter requires one webhook worker and loses state on restart; never rely on an old code after deployment. Do not increase worker count before a separately reviewed durable shared-state design.
5. Only after the owner explicitly approves the above, set both independent tracking switches on the verified target. Check disabled mode first, then test a single authorized synthetic customer (and another account with the same phone). Rollback is to disable both switches. Never test with a real customer's data without their consent and verified ownership.

## Administrator workflow after safe enablement

1. Receive the tracking request in the **private** LINE OA chat. The customer sends `ติดตามงาน <registered phone>`, or selects the menu and sends the number. For an additional job when they already have a linked job, use `ผูกงานเพิ่ม <registered phone>`. Do not ask the customer to post phone numbers or reference information in group/public chats. The bot's short-lived T-… code is proof of the signed requesting LINE account and its claimed phone, **not** proof of actual order ownership.
2. In the separate owner-only admin registry, locate the actual WM order from existing trusted records. Independently check the established prior chat and an order reference or evidence already known to the customer; verify that the LINE account and recorded phone belong to the order owner. Do not bind by phone alone. An inquiry, unrecognized or ambiguous order, an unmatched LINE identity, or any MEMOIR order is a handoff with no mapping. Do not reuse a job reference based on a row number or telephone number.
3. Use one stable, owner-assigned WM-only job identifier, such as the **synthetic** example `WM-TEST-0001`. Determine actual production status from the team; do not infer completion from payment/CLOSED.
4. In the signed, private admin LINE chat only, prepare one row using:
   `WM TRACK APPROVE T-<code> | WM-<verified permanent job id> | <customer display name> | <verified production status>`.
   A challenge expires after 15 minutes, is single use, and binds only the original signed customer request. The command never writes a sheet. The stable tracking ID is HMAC-derived from the verified job ID; re-enrolling a job yields the same ID rather than a duplicate.
5. Record the tracking ID and permanent WM job reference in the private admin registry. Check for the ID in the dedicated read model: add one row only if new; if it exists, independently reverify before replacing that exact existing row. Do not append duplicates, share the row or reveal hashes. The draft reader fails closed on duplicate IDs, malformed rows, scope drift, invalid statuses or ambiguous matches. Copy only the prepared nine values as plain text. No accounting/CRM data.
6. The authorized customer sees only the verified display name and current allowlisted statuses of their matching approved jobs. Other LINE users, incorrect phones, expired/revoked mappings, invalid statuses or missing readers get no customer data. For all ambiguous or unresolved attempts, the bot stays in the generic admin handoff mode.
7. Recheck status in the job source before updating the private read model. Approval validity is bounded; reverify at most every 14 days by the default prepared row. Revoke the old binding before a phone/LINE change; use `REVOKED` and remove the old row when replacing the verified binding. For an unexpected problem, immediately disable both tracking switches, stop writes, review private mappings, and use manual admin replies until safe.

## Test evidence

The synthetic suite executes the real signed-webhook callback and reader dispatch with stubbed LINE/Sheets, with no live accounts, writes, tokens or customer records. Tests cover default-disabled card, reader configuration, wrong LINE account/same number, wrong number/same account, invalid signature, revoked/expired and malformed rows, duplicate stable job IDs, additional-job enrollment, challenge expiry, owner-only admin command, and actual status card showing only name and the approved current statuses. Run:

`PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -p 'test_*tracking*.py'`

Live LINE delivery, actual Viewer-only scope and customer identity are **not** demonstrated by synthetic tests. Do not describe this as live until verified.
