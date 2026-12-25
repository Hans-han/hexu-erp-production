// Imported IDs stay strings, including those with more than 15 decimal digits.
export function parseEvidence(raw,balance,report,rows){
  const lines=raw.trim().split(/\r?\n/).filter(t=>t.trim())
  if(/^账户/.test(lines[0]))lines.shift()
  if(!lines.length||lines.length>200)throw Error('每批粘贴 1 至 200 行。')
  const index=new Map(rows.map(r=>[r.account_id,r]))
  const seen=new Set()
  const money=/^(0|[1-9]\d{0,10})(\.\d{1,2})?$/
  const entries=lines.map((line,i)=>{
    const fail=msg=>{throw Error('第 '+(i+1)+' 行 · '+msg)}
    const fields=line.split(line.includes('\t')?'\t':',').map(s=>s.trim())
    if(fields.length!==4)fail('需要四列，请按下方格式粘贴，不要使用千位逗号。')
    const [id,x,y,reference]=fields
    const account_id=id.replace(/^'/,'')
    const row=index.get(account_id)
    if(!row||!/^\d+$/.test(account_id))fail('未匹配当前筛选内的完整账户 ID，请在表格中使用文本格式。')
    if(seen.has(account_id))fail('同一账户只能出现一次。')
    seen.add(account_id)
    if(!reference||reference.length>100)fail('请填写报表或凭证编号。')
    const common={account_id,company_id:row.company_id,reference}
    if(balance){
      if(!row.editable_balance)fail('账户归属待核，不能补录。')
      if(!money.test(x)||!/^([01]\d|2[0-3]):[0-5]\d$/.test(y))fail('请核对单户余额和采集时间。')
      return {...common,action:'balance',balance:x,time:y,day:report.day,version:row.balance_version}
    }
    if(!row.editable_split)fail('昨日全域日报缺失或归属冲突。')
    if(!x&&!y||[x,y].some(v=>v&&!money.test(v)))fail('请至少输入一项有效金额。')
    if((x&&row.latest.roi2_split_issue)||(y&&row.latest.standard_split_issue))fail('推广分项冲突，请先核对同日千川原表。')
    if(row.latest.standard_official&&y)fail('已有核实的标准推广消耗，请留空第二项金额。')
    if((row.latest.grant_official||row.latest.grant_source==='方舟昨日全域')&&x)fail('已有核实的全域赠款，请留空第一项金额。')
    const cents=s=>{const [a,b='']=s.split('.');return 100*Number(a)+Number(b.padEnd(2,'0'))}
    if(x&&cents(x)>row.yesterday_cents)fail('全域赠款超过全域消耗。')
    return {...common,action:'split',grant:x,standard:y,cost_cents:row.yesterday_cents,day:report.summary.end,version:row.split_version}
  })
  return entries
}
