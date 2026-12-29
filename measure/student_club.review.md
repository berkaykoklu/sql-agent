# Review of the new catalog

This page names closed columns. Do not send it to a model.

## Decide: open these columns?

They are closed now. If the agent must search or show them, add them to `open`.

- [ ] `attendance.link_to_event`: a key made of words
- [ ] `attendance.link_to_member`: a key made of words
- [ ] `budget.budget_id`: a key made of words
- [ ] `budget.category`: text that can hold names or free words
- [ ] `budget.link_to_event`: a key made of words
- [ ] `event.event_id`: a key made of words
- [ ] `event.event_name`: text that can hold names or free words
- [ ] `event.type`: text that can hold names or free words
- [ ] `event.location`: text that can hold names or free words
- [ ] `expense.expense_id`: a key made of words
- [ ] `expense.link_to_budget`: a key made of words
- [ ] `income.income_id`: a key made of words
- [ ] `income.source`: text that can hold names or free words
- [ ] `income.link_to_member`: a key made of words
- [ ] `major.major_id`: a key made of words
- [ ] `major.major_name`: text that can hold names or free words
- [ ] `major.department`: text that can hold names or free words
- [ ] `major.college`: text that can hold names or free words
- [ ] `member.member_id`: a key made of words
- [ ] `member.position`: text that can hold names or free words
- [ ] `member.t_shirt_size`: text that can hold names or free words
- [ ] `member.link_to_major`: a key made of words
- [ ] `zip_code.city`: text that can hold names or free words
- [ ] `zip_code.county`: text that can hold names or free words
- [ ] `zip_code.state`: text that can hold names or free words

## Closed, because they look sensitive

Open one only if its values may go to the model provider.

- [ ] `event.notes`: free text
- [ ] `expense.expense_description`: free text
- [ ] `expense.cost`: a business secret
- [ ] `income.notes`: free text
- [ ] `member.first_name`: a person, contact data or a secret
- [ ] `member.last_name`: a person, contact data or a secret
- [ ] `member.email`: contact data
- [ ] `member.phone`: contact data
- [ ] `member.zip`: contact data
- [ ] `zip_code.zip_code`: contact data

## Check these guesses

The agent does not see them. Correct each one, and copy it to the note of the column in the catalog.

- [ ] expense.link_to_member: A text key that appears to identify the member associated with the expense; no join target is shown.

## Open now

The agent can read these columns, and their values can go to the model provider. Close each one that must stay secret.

- [ ] `budget`: spent, remaining, amount, event_status
- [ ] `event`: event_date, status
- [ ] `expense`: expense_date, approved, link_to_member
- [ ] `income`: date_received, amount
- [ ] `zip_code`: type, short_state

## Questions for the company

Write each answer as one short sentence in `rules` of the catalog. The agent reads them before each question.

- [ ] Which income rows should count toward total income from income.amount?
- [ ] Should reported income from income.amount include tax?
- [ ] Should expense totals include rows where expense.approved is empty?
- [ ] Which budget.event_status values count toward the active total of budget.amount?
- [ ] Should spending reports use budget.spent or a total from expense records?
- [ ] Should available budget use stored budget.remaining or be recalculated from budget.amount and actual spending?
- [ ] Which status takes precedence when budget.event_status and event.status disagree?
- [ ] Which columns join budget to event without duplicating budget rows?
- [ ] Which columns assign expense rows to a budget?
- [ ] What currency and unit are used for budget.amount, budget.spent, budget.remaining, and income.amount?

## PostgreSQL: give the login of the agent these rights only

```sql
GRANT SELECT ("spent", "remaining", "amount", "event_status") ON "budget" TO agent_login;
GRANT SELECT ("event_date", "status") ON "event" TO agent_login;
GRANT SELECT ("expense_date", "approved", "link_to_member") ON "expense" TO agent_login;
GRANT SELECT ("date_received", "amount") ON "income" TO agent_login;
GRANT SELECT ("type", "short_state") ON "zip_code" TO agent_login;
```
