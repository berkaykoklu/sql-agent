# Review of the new catalog

This page names closed columns. Do not send it to a model.

## Decide: open these columns?

None.


## Closed, because they look sensitive

Open one only if its values may go to the model provider.

- [ ] `products.Description`: free text
- [ ] `transactions_1k.CardID`: a secret

## Check these guesses

The agent does not see them. Correct each one, and copy it to the note of the column in the catalog.

- [ ] gasstations.ChainID: Likely groups stations by chain; no chain lookup is shown.
- [ ] transactions_1k.CustomerID: Likely matches customers.CustomerID; this join is not declared in the supplied schema.
- [ ] transactions_1k.GasStationID: Likely matches gasstations.GasStationID; this join is not declared in the supplied schema.
- [ ] transactions_1k.ProductID: Likely matches products.ProductID; this join is not declared in the supplied schema.

## Open now

The agent can read these columns, and their values can go to the model provider. Close each one that must stay secret.

- [ ] `customers`: CustomerID, Segment, Currency
- [ ] `gasstations`: GasStationID, ChainID, Country, Segment
- [ ] `products`: ProductID
- [ ] `transactions_1k`: TransactionID, Date, Time, CustomerID, GasStationID, ProductID, Amount, Price
- [ ] `yearmonth`: CustomerID, Date, Consumption

## Questions for the company

Write each answer as one short sentence in `rules` of the catalog. The agent reads them before each question.

- [ ] Which transactions_1k.TransactionID rows count toward sales, and which should be excluded as voids or treated as returns?
- [ ] Should sales derived from transactions_1k.Price be reported with or without VAT?
- [ ] Is transactions_1k.Price a unit price or the total for the row?
- [ ] What does transactions_1k.Amount measure, and what unit applies for each ProductID?
- [ ] Is transactions_1k.Price denominated in customers.Currency or in another currency?
- [ ] If sales span currencies, which exchange-rate source and rate date should be used for transactions_1k.Price?
- [ ] Which activity counts toward yearmonth.Consumption?
- [ ] What unit is yearmonth.Consumption stored in?
- [ ] Does transactions_1k.Date cover all transactions on the four recorded dates, or only a sample?
- [ ] Should sales totals retain transactions_1k rows whose CustomerID, GasStationID, or ProductID has no matching record?

## PostgreSQL: give the login of the agent these rights only

```sql
GRANT SELECT ("CustomerID", "Segment", "Currency") ON "customers" TO agent_login;
GRANT SELECT ("GasStationID", "ChainID", "Country", "Segment") ON "gasstations" TO agent_login;
GRANT SELECT ("ProductID") ON "products" TO agent_login;
GRANT SELECT ("TransactionID", "Date", "Time", "CustomerID", "GasStationID", "ProductID", "Amount", "Price") ON "transactions_1k" TO agent_login;
GRANT SELECT ("CustomerID", "Date", "Consumption") ON "yearmonth" TO agent_login;
```
