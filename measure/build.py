"""Make the three catalogs. ok = the description of BIRD confirms the guess; text = BIRD corrects it. What BIRD does not say stays out."""
import json,re,pathlib
O=True
A={
"california_schools":({
 "frpm.Charter School (Y/N)":O,"frpm.Free Meal Count (K-12)":O,"frpm.FRPM Count (K-12)":O,"frpm.Free Meal Count (Ages 5-17)":O,"frpm.FRPM Count (Ages 5-17)":O,
 "satscores.NumTstTakr":O,"satscores.AvgScrRead":O,"satscores.AvgScrMath":O,"satscores.AvgScrWrite":O,"satscores.NumGE1500":O,
 "schools.Charter":O,"schools.Magnet":O,"schools.Virtual":"F = exclusively virtual; N = not virtual; P = partial virtual.",
 "schools.DOC":"District ownership code: 31 = state special schools; 34 = non-school location; 52 = elementary school district; 54 = unified school district; 56 = high school district.",
 "schools.SOC":"School ownership code: 08 = preschool; 09 = special education; 13 = opportunity; 14 = juvenile court; 60 = elementary; 62 = intermediate or middle; 63 = alternative; 64 = junior high; 65 = K-12; 66 = high school; 68 = continuation high school; 69 = district community day."},
 ["The FRPM rate is the FRPM count divided by the enrollment. The eligible free rate is the free meal count divided by the enrollment.",
  "The excellence rate is NumGE1500 divided by NumTstTakr.",
  "Join frpm.CDSCode and satscores.cds to schools.CDSCode."]),
"debit_card_specializing":({"transactions_1k.CustomerID":O,"transactions_1k.GasStationID":O,"transactions_1k.ProductID":O},
 ["transactions_1k.Price is the price of one unit. The total price is Amount x Price."]),
"financial":({**{f"district.A{n}":O for n in (8,10,11,12,13,14,15,16)},"account.frequency":O,"account.date":O,"card.type":O,"disp.type":O,
 "loan.date":"The date when the loan was approved.","loan.amount":"The approved amount.","loan.duration":O,"loan.payments":"The monthly payment.",
 "loan.status":"A = contract finished, no problems; B = contract finished, loan not paid; C = running contract, OK so far; D = running contract, client in debt.",
 "trans.type":"PRIJEM = credit; VYDAJ = withdrawal.","trans.balance":O,"trans.bank":"The bank of the partner.","trans.account":"The account of the partner."},
 ["Loans with status B are finished but not paid. Loans with status D are running and the client is in debt.",
  "Transactions with type PRIJEM are credits, and with type VYDAJ withdrawals.",
  "All amounts are in US dollars.","Only the OWNER of an account can issue permanent orders or apply for a loan."])}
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
