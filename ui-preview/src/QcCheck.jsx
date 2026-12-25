import React,{useState} from 'react'
import {Button,money,Tag} from './ui.jsx'
import {post,api} from './liveApi.js'
import {downloadCSV} from './adMonitorRows.js'
import {checkRows,exportDiff,readSheet,template,totals} from './qcCheck.js'

const path='/api/ad-monitor'
const PER_PAGE=10

function Breakdown({row}){
  const groups=['全域消耗','全域赠款','全域非赠款','标准推广','标准赠款','标准非赠款']
  return <details className="qc-detail">
    <summary>{row.id} · {row.name||row.sourceName||'客户待核'}　<Tag tone={row.issues.length?'amber':'green'}>{row.status}</Tag>
      <small>全域差额 {money(row.delta)}　{row.issues.join('、')}</small></summary>
    <small>工作台 {row.name||'—'}　源表 {row.sourceName||'—'}　凭证 {row.reference||'—'}</small>
    <dl className="qc-matrix"><dt>同日明细</dt><dd>工作台</dd><dd>源表</dd><dd>差额</dd>
      {groups.map((label,i)=>{
        const a=row.erp[i],b=row.vals[i]
        return <React.Fragment key={label}><dt>{label}</dt><dd>{money(a)}</dd><dd>{money(b)}</dd>
          <dd>{a==null||b==null?'—':money(b-a)}</dd></React.Fragment>
      })}
    </dl>
  </details>
}

export default function QcCheck({rows,report,editable,refresh}){
  const day=report.summary.end
  const stats=totals(rows)
  const [text,set]=useState('')
  const [result,show]=useState(null)
  const [error,fail]=useState('')
  const [busy,wait]=useState(false)
  const [page,go]=useState(0)
  const [status,filter]=useState('')
  const [confirmed,confirm]=useState(false)

  function clear(value){set(value);show(null);go(0);fail('');filter('');confirm(false)}
  async function load(e){
    const file=e.target.files?.[0]
    e.target.value=''
    if(!file)return
    clear('');wait(true)
    try{
      if(file.size>2000000)throw Error('请分批上传，每次最多 2 MB')
      clear(new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer()))
    }catch(e){fail(e instanceof TypeError?'请选择 UTF-8 格式的 CSV 文件':e.message)}
    finally{wait(false)}
  }
  function inspect(){
    clear(text)
    try{show(checkRows(day,rows,readSheet(text,day)))}catch(e){fail(e.message)}
  }
  async function save(){
    if(busy||!editable||!confirmed||!result?.pending.length||result.pending.length>200)return
    const entries=result.pending
    wait(true);fail('')
    try{
      const r=await post(path,{action:'batch',rows:entries,confirmed:true})
      const latest=await api(path+'?kind=monitor&day='+report.day)
      const next=checkRows(day,latest.rows,readSheet(text,day))
      const ok=new Set(next.list.filter(a=>a.status==='一致').map(a=>a.id))
      const accounts=new Map(latest.rows.map(a=>[a.account_id,a]))
      if(!r.ok||r.count!==entries.length||entries.some(a=>!ok.has(a.account_id)||
          accounts.get(a.account_id)?.split_version!==a.version+1))
        throw Error('提交后回查不一致，请重新读取核实，勿重复登记。')
      refresh({action:'batch',count:entries.length,day})
    }catch(e){show(null);confirm(false);fail(e.message)}
    finally{wait(false)}
  }
  const visible=result?.list.filter(r=>!status||r.status===status)||[]
  return <details className="am-evidence qc-check">
    <summary>逐户核对千川日报 · {day}　{stats.active} 个正消耗账户 · {stats.clients} 个已确认投放客户</summary>
    <fieldset disabled={busy}>
      <div className="am-stats">
        <div><small>日报账户</small><strong>{stats.accounts}</strong></div>
        <div><small>正消耗账户</small><strong>{stats.active}</strong></div>
        <div><small>已确认投放客户</small><strong>{stats.clients}</strong></div>
        <div><small>全域{stats.missing?'已报小计':'合计'}</small><strong>{money(stats.subtotal)}</strong></div>
      </div>
      <small>{day} · 仅当前筛选，客户按当日公司编号去重。{stats.unresolved} 个正消耗账户归属待查，{stats.missing} 个账户当日未报金额。全域和标准推广各自按同日赠款＋非赠款计算，有总额时自动核对。</small>
      <div className="row">
        <Button onClick={()=>downloadCSV(template(day,rows),'千川日报模板-'+day+'.csv')}>下载当日模板</Button>
        <label>导入 CSV <input aria-label="导入千川日报" type="file" accept=".csv,.tsv,text/csv" onChange={load}/></label>
      </div>
      <label>带表头可任意排序，无表头按模板十列粘贴。金额为元，账户 ID 用文本，未知留空。
        <textarea aria-label="千川日报明细" value={text} maxLength={2000000} onChange={e=>clear(e.target.value)}
          placeholder="日期、账户ID、公司名称、标准推广赠款消耗、标准推广非赠款消耗、全域推广赠款消耗、全域推广非赠款消耗、凭证号"/>
      </label>
      <small>支持 UTF-8 CSV 或从 Excel 复制，最多 5,000 行。忽略昨日、截止时点、竞价及商务列。仅确认补录时提交对应账户和分项。</small>
      <div className="row"><Button kind="soft" disabled={!text} onClick={inspect}>核对逐户差异</Button>
        {text&&<Button onClick={()=>clear('')}>清空源表</Button>}</div>
      {error&&<p role="alert" className="am-note">{error}</p>}
      {result&&<>
        <p role="status" className={result.issues?'am-note':'am-positive'}>对照 {result.list.length} 户，差异 {result.issues} 户。可比较全域金额 {result.matched} 户，源表减工作台合计 {money(result.delta)}。缺报与重复不参与差额汇总。</p>
        <div className="row">
          <select aria-label="筛选千川核对结果" value={status} onChange={e=>{filter(e.target.value);go(0);confirm(false)}}>
            {['','差异','可补录','一致'].map(k=><option value={k} key={k}>{k||'全部核对结果'}（{k?result.list.filter(r=>r.status===k).length:result.list.length}）</option>)}
          </select>
          <Button disabled={!visible.length} onClick={()=>downloadCSV(exportDiff(day,visible),'千川逐户核对-'+day+'.csv')}>导出当前核对结果</Button>
        </div>
        {visible.slice(page*PER_PAGE,(page+1)*PER_PAGE).map(r=><Breakdown row={r} key={r.id}/>)}
        {visible.length>PER_PAGE&&<div className="row"><Button disabled={page===0} onClick={()=>go(page-1)}>上页</Button>
          {page+1} / {Math.ceil(visible.length/PER_PAGE)}
          <Button disabled={page+1>=Math.ceil(visible.length/PER_PAGE)} onClick={()=>go(page+1)}>下页</Button></div>}
        {editable&&result.pending.length>0&&(!status||status==='可补录')&&<>
          {result.pending.length>200?<p>请分批粘贴，每批最多 200 户可补录明细。</p>:<>
            <label className="qc-confirm"><input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)}/>
              我已复核 {day} 全部 {result.pending.length} 户可补录分项和凭证，含其他页。差异户将跳过，不更新钱包或财务账。</label>
            <div><Button kind="primary" disabled={!confirmed||busy} onClick={save}>确认补录 {result.pending.length} 户并回查</Button></div>
          </>}
        </>}
        {!editable&&<small>当前账号只可核对，补录须由有权限的员工操作。</small>}
      </>}
    </fieldset>
  </details>
}
