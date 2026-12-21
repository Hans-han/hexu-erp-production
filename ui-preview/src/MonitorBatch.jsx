import React,{useState} from 'react'
import {parseEvidence} from './monitorBatch.js'
import {post,api} from './liveApi.js'
import {Button} from './ui.jsx'

const path='/api/ad-monitor'
export default function MonitorBatch({rows,report,refresh}){
  const [balance,choose]=useState(true)
  const [text,set]=useState('')
  const [items,preview]=useState(null)
  const [error,fail]=useState('')
  const [busy,wait]=useState(false)
  const day=balance?report.day:report.summary.end
  function reset(){fail('');preview(null)}
  function check(){
    reset()
    try{preview(parseEvidence(text,balance,report,rows))}catch(e){fail(e.message)}
  }
  async function save(){
    if(busy||!items)return
    wait(true);fail('')
    try{
      const r=await post(path,{action:'batch',rows:items,confirmed:true})
      const latest=await api(path+'?kind=monitor&day='+report.day)
      const map=new Map(latest.rows.map(row=>[row.account_id,row]))
      if(!r.ok||r.count!==items.length||items.some(a=>map.get(a.account_id)?.[a.action+'_version']!==a.version+1))
        throw Error('已提交，但未能核实全部记录，请先刷新核对。')
      refresh({action:'batch',count:r.count,day})
    }catch(e){preview(null);fail(e.message)}
    finally{wait(false)}
  }
  return <details className="am-evidence">
    <summary>批量核对方舟报表</summary>
    <fieldset disabled={busy} style={{display:'grid',gridTemplateColumns:'1fr',gap:10,minWidth:0}}>
      <label>报表内容<select value={balance?'balance':'split'} onChange={e=>{choose(e.target.value==='balance');set('');reset()}}>
        <option value="balance">单户可用余额 · {report.day}</option><option value="split">推广拆分 · {report.summary.end}</option>
      </select></label>
      <p>{day} · 从表格复制四列，最多 200 行。金额按元填，账户 ID 保留完整数字。只匹配当前筛选的账户。</p>
      <label>{balance?'账户 ID、单户余额、采集时间（HH:MM）、凭证号':'账户 ID、全域赠款、标准推广、凭证号'}
        <textarea style={{width:'100%',minHeight:86}} aria-label="粘贴方舟明细" value={text} onChange={e=>{set(e.target.value);reset()}}/>
      </label>
      <small>{balance?'仅限单户余额，请排除共享钱包和竞价参考余额。':'缺项留空将沿用同日有效补录。已核实的接口赠款不能覆盖。'} 不修改方舟和财务账。</small>
      {error&&<p role="alert" className="am-note">{error}</p>}
      {!items?<Button onClick={check}>检查明细</Button>:<>
        <strong>{day} · 共 {items.length} 户，其中 {items.filter(r=>r.version>0).length} 户将新增修订版</strong>
        <div style={{maxHeight:180,overflow:'auto'}}>
          {items.map(r=><div key={r.account_id}>{r.account_id} · {rows.find(x=>x.account_id===r.account_id).customer} · {balance?r.balance+' 元 / '+r.time:'赠款 '+(r.grant||'不改')+' / 标准 '+(r.standard||'不改')} · {r.reference}</div>)}
        </div>
        <div className="row"><Button onClick={reset}>返回核对</Button><Button kind="primary" onClick={save}>{busy?'正在核实…':'确认登记 '+items.length+' 户'}</Button></div>
      </>}
    </fieldset>
  </details>
}
