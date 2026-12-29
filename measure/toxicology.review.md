# Review of the new catalog

This page names closed columns. Do not send it to a model.

## Decide: open these columns?

None.


## Closed, because they look sensitive

None.


## Check these guesses

The agent does not see them. Correct each one, and copy it to the note of the column in the catalog.

- [ ] atom.element: Lowercase element symbols: br = bromine, c = carbon, cl = chlorine, f = fluorine, h = hydrogen, n = nitrogen, na = sodium, o = oxygen, p = phosphorus, s = sulfur.
- [ ] bond.bond_type: '-' = single bond, '=' = double bond, '#' = triple bond.

## Open now

The agent can read these columns, and their values can go to the model provider. Close each one that must stay secret.

- [ ] `atom`: atom_id, molecule_id, element
- [ ] `bond`: bond_id, molecule_id, bond_type
- [ ] `connected`: atom_id, atom_id2, bond_id
- [ ] `molecule`: molecule_id, label

## Questions for the company

Write each answer as one short sentence in `rules` of the catalog. The agent reads them before each question.

- [ ] For bond counts per molecule, should every bond.bond_id count or only those referenced by connected.bond_id?
- [ ] For atom counts per molecule, should atom.element = 'h' be included?
- [ ] What do '+' and '-' mean in molecule.label?
- [ ] Are implicit hydrogens omitted from atom.element = 'h' rows?
- [ ] Does connected store both endpoint orders in connected.atom_id and connected.atom_id2 for each connected.bond_id?
- [ ] Is atom.atom_id globally unique or unique only within atom.molecule_id?
- [ ] Is bond.bond_id globally unique or unique only within bond.molecule_id?

## PostgreSQL: give the login of the agent these rights only

```sql
GRANT SELECT ("atom_id", "molecule_id", "element") ON "atom" TO agent_login;
GRANT SELECT ("bond_id", "molecule_id", "bond_type") ON "bond" TO agent_login;
GRANT SELECT ("atom_id", "atom_id2", "bond_id") ON "connected" TO agent_login;
GRANT SELECT ("molecule_id", "label") ON "molecule" TO agent_login;
```
