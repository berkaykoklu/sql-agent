# Review of the new catalog

This page names closed columns. Do not send it to a model.

## Decide: open these columns?

They are closed now. If the agent must search or show them, add them to `open`.

- [ ] `district.A2`: text that can hold names or free words
- [ ] `district.A3`: text that can hold names or free words
- [ ] `district.A4`: text that can hold names or free words
- [ ] `district.A5`: text that can hold names or free words
- [ ] `district.A6`: text that can hold names or free words
- [ ] `district.A7`: text that can hold names or free words
- [ ] `order.k_symbol`: text that can hold names or free words
- [ ] `trans.operation`: text that can hold names or free words
- [ ] `trans.k_symbol`: text that can hold names or free words

## Closed, because they look sensitive

Open one only if its values may go to the model provider.

- [ ] `client.gender`: a person
- [ ] `client.birth_date`: a person

## Check these guesses

The agent does not see them. Correct each one, and copy it to the note of the column in the catalog.

- [ ] account.frequency: Statement frequency: POPLATEK MESICNE = monthly; POPLATEK TYDNE = weekly; POPLATEK PO OBRATU = after each transaction.
- [ ] account.date: Account opening date.
- [ ] card.type: classic = standard card; gold = premium card; junior = youth card.
- [ ] disp.type: OWNER = account owner; DISPONENT = authorized user who is not the owner.
- [ ] district.A8: Number of municipalities with more than 10,000 inhabitants.
- [ ] district.A9: Number of cities.
- [ ] district.A10: Percentage of inhabitants living in urban areas.
- [ ] district.A11: Average salary.
- [ ] district.A12: Unemployment rate for 1995, expressed as a percentage.
- [ ] district.A13: Unemployment rate for 1996, expressed as a percentage.
- [ ] district.A14: Number of entrepreneurs per 1,000 inhabitants.
- [ ] district.A15: Number of reported crimes in 1995.
- [ ] district.A16: Number of reported crimes in 1996.
- [ ] loan.date: Loan origination date.
- [ ] loan.amount: Original loan principal, rather than the remaining balance.
- [ ] loan.duration: Loan term in months.
- [ ] loan.payments: Scheduled monthly installment amount, not a count of payments or a record of actual repayments.
- [ ] loan.status: A = ended and repaid; B = ended with debt unpaid; C = active and current; D = active and in arrears.
- [ ] order.account_id: Joins to the account that sends the payment.
- [ ] order.amount: Amount per scheduled payment, not a total of executed payments.
- [ ] trans.type: PRIJEM = inflow or credit; VYBER = cash withdrawal; VYDAJ = debit or outgoing payment.
- [ ] trans.balance: Account balance after the transaction, not the amount moved by the transaction.
- [ ] trans.bank: Likely the counterparty's bank: sending bank for an inflow and receiving bank for an outflow.
- [ ] trans.account: Likely the counterparty account number within trans.bank, not the local account key in trans.account_id.

## Open now

The agent can read these columns, and their values can go to the model provider. Close each one that must stay secret.

- [ ] `account`: account_id, district_id, frequency, date
- [ ] `card`: card_id, disp_id, type, issued
- [ ] `client`: client_id, district_id
- [ ] `disp`: disp_id, client_id, account_id, type
- [ ] `district`: district_id, A8, A9, A10, A11, A12, A13, A14, A15, A16
- [ ] `loan`: loan_id, account_id, date, amount, duration, payments, status
- [ ] `order`: order_id, account_id, bank_to, account_to, amount
- [ ] `trans`: trans_id, account_id, date, type, amount, balance, bank, account

## Questions for the company

Write each answer as one short sentence in `rules` of the catalog. The agent reads them before each question.

- [ ] Which loan.status codes count as open debt, including loans that have ended with unpaid amounts?
- [ ] Which field or source gives outstanding principal as of a reporting date, rather than original loan.amount?
- [ ] Which trans.type codes count toward reported inflows and outflows?
- [ ] Should cash flow based on trans.amount exclude transfers between the bank's own accounts?
- [ ] Does trans.amount carry its own sign, or should direction come from trans.type?
- [ ] Which column determines the closing trans.balance when multiple transactions share trans.account_id and trans.date?
- [ ] Does trans.date represent the posting date or the effective date for period reporting?
- [ ] Does loan.payments include interest and fees, or only principal?
- [ ] What currency and scale are used for loan.amount, loan.payments, order.amount, trans.amount, and trans.balance?
- [ ] When reporting by client, which disp.type rows should receive credit for amounts linked to disp.account_id?

## PostgreSQL: give the login of the agent these rights only

```sql
GRANT SELECT ("account_id", "district_id", "frequency", "date") ON "account" TO agent_login;
GRANT SELECT ("card_id", "disp_id", "type", "issued") ON "card" TO agent_login;
GRANT SELECT ("client_id", "district_id") ON "client" TO agent_login;
GRANT SELECT ("disp_id", "client_id", "account_id", "type") ON "disp" TO agent_login;
GRANT SELECT ("district_id", "A8", "A9", "A10", "A11", "A12", "A13", "A14", "A15", "A16") ON "district" TO agent_login;
GRANT SELECT ("loan_id", "account_id", "date", "amount", "duration", "payments", "status") ON "loan" TO agent_login;
GRANT SELECT ("order_id", "account_id", "bank_to", "account_to", "amount") ON "order" TO agent_login;
GRANT SELECT ("trans_id", "account_id", "date", "type", "amount", "balance", "bank", "account") ON "trans" TO agent_login;
```
