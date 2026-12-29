"""Make the three catalogs. ok = the description of BIRD confirms the guess; text = BIRD corrects it. What BIRD does not say stays out."""
import json,re,pathlib
O=True
A={
"toxicology":({"atom.element":O,"bond.bond_type":O},
 ["In molecule.label, + means that the molecule is carcinogenic, and - means that it is not.","Each atom_id and each bond_id is unique."]),
"student_club":({"expense.link_to_member":"The member who incurred the expense."},
 ["budget.spent is a summary of the expense table.","budget.amount = spent + remaining. If remaining is below 0, the cost is higher than the budget.",
  "All amounts are in dollars.","Join budget.link_to_event to event.event_id.","Join expense.link_to_budget to budget.budget_id."])}
base=pathlib.Path("measure"); 
for k in ("scan","nothing"): (base/k).mkdir(exist_ok=True)
for d,(answers,rules) in A.items():
    c=json.loads((base/f"{d}.json").read_text()); page=(base/f"{d}.review.md").read_text()
    part=page.split("## Check these guesses")[1].split("\n## ")[0]
    left=dict(re.findall(r"^- \[ \] (.+?): (.+)$",part,re.M)); used=0
    for name,a in answers.items():
        t,col=name.split(".",1); text=left.pop(name) if a is O else (left.pop(name),a)[1]
        c["tables"][t]["columns"][col]=re.sub(r"^Likely (the |counts )?",lambda m:{"the ":"The ","counts ":"Counts "}.get(m[1],""),text).replace("likely means","means"); used+=1
    for t in c["tables"].values(): t.pop("open"); t.pop("values",None)
    c={"open":"all","rules":rules,"tables":c["tables"]}
    (base/"scan"/f"{d}.json").write_text(json.dumps(c,indent=1,ensure_ascii=False)+"\n")
    (base/"nothing"/f"{d}.json").write_text('{"open": "all"}\n')
    print(d,"answered",used,"not answered",list(left),"rules",len(rules))
