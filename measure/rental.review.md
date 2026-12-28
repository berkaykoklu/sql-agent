# Review of the new catalog

This page names closed columns. Do not send it to a model.

## Decide: open these columns?

They are closed now. If the agent must search or show them, add them to `open`.

- [ ] `branches.city`: text that can hold names or free words
- [ ] `car_classes.class_name`: text that can hold names or free words
- [ ] `cars.model`: text that can hold names or free words

## Closed, because they look sensitive

Open one only if its values may go to the model provider.

- [ ] `damages.repair_cost`: a business secret

## Check these guesses

Correct each wrong one. Then remove the words "not confirmed".

- [ ] branches.city_tax_rate: Candidate tax rate for rentals linked by branch_id; rate scale and taxable charges are unconfirmed.
- [ ] car_classes.insurance_rate: Candidate insurance rate for rentals, reached through cars.class_id; whether it is a percentage or a daily charge is unconfirmed.
- [ ] cars.sold: Likely 0 = not sold, 1 = sold. The flag does not show when the car was sold.
- [ ] damages.disputed: Likely 0 = not disputed, 1 = disputed. Whether disputed records count in financial totals is unconfirmed.
- [ ] rentals.state: C likely means closed or completed; O likely means open; T is unclear. Do not infer which states count in sales.

## Open now

The agent can read these columns, and their values can go to the model provider. Close each one that must stay secret.

- [ ] `branches`: branch_id, city_tax_rate
- [ ] `car_classes`: class_id, insurance_rate
- [ ] `cars`: car_id, class_id, sold
- [ ] `damages`: damage_id, rental_id, disputed
- [ ] `rentals`: rental_id, branch_id, car_id, start_date, days, daily_price, state

## Questions for the company

Write each answer as one short sentence in `rules` of the catalog. The agent reads them before each question.

- [ ] Which rentals.state codes count toward rental sales?
- [ ] Should reported rental sales include tax calculated using branches.city_tax_rate?
- [ ] Does rentals.daily_price already include city tax?
- [ ] Does rentals.daily_price already include insurance?
- [ ] What unit is car_classes.insurance_rate stored in: fraction, percent, or currency per day?
- [ ] Is branches.city_tax_rate stored as a fraction or a percent?
- [ ] Which charges are taxable at branches.city_tax_rate?
- [ ] Should charges from damages linked by damages.rental_id count toward rental sales?
- [ ] Which damages.disputed codes count toward damage revenue?
- [ ] Should cars.sold affect whether past rentals for that car count toward sales?

## PostgreSQL: give the login of the agent these rights only

```sql
GRANT SELECT ("branch_id", "city_tax_rate") ON "branches" TO agent_login;
GRANT SELECT ("class_id", "insurance_rate") ON "car_classes" TO agent_login;
GRANT SELECT ("car_id", "class_id", "sold") ON "cars" TO agent_login;
GRANT SELECT ("damage_id", "rental_id", "disputed") ON "damages" TO agent_login;
GRANT SELECT ("rental_id", "branch_id", "car_id", "start_date", "days", "daily_price", "state") ON "rentals" TO agent_login;
```
