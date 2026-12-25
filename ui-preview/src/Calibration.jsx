import React from 'react'
import {IconArrowRight} from '@tabler/icons-react'
import {Button,Tabs,Tag} from './ui.jsx'
import './calibration.css'

const destinations=[['pricing','核价与进项'],['alignment','开票品名对应'],['names','导入供方表'],['maintenance','资料维护']]

export function CalibrationHeader({go,view,openDesk}){
 return <>
  <div className="page-heading">
    <h1>校准维护</h1>
    <div className="row">
      {view==='pricing'&&<Button onClick={()=>openDesk('sales-desk',{initial:'rules'})}>价目表与费率</Button>}
      <Button onClick={()=>go({page:'trade',view:'orders'})}>销售单 <IconArrowRight size={15}/></Button>
    </div>
  </div>
  <Tabs label="校准维护" options={destinations} value={view} onChange={key=>{
    if(key!==view)go(key==='names'?{page:'names'}:{page:'trade',view:key})
  }}/>
 </>
}

export function NamePairs({data,openDesk}){
 const rows=data.rows
 return <>
  <div className="table-wrap ca-pairs"><table aria-label="开票品名对应">
    <thead><tr><th>销售单 / 商品</th><th>吉客云库存</th><th>上游进项品名</th><th>开票品名 / 台账</th><th>核对</th></tr></thead>
    <tbody>{rows.map(r=>{
      const a=r.alignment, p=a.product
      const checkItem=a.issue&&!p&&!a.priced
      const action=a.queue==='closed'?['sale','查看订单']:a.priced?['aliases','查看对应']:
        checkItem?['price','核对货号']:['incoming',a.draft?'查看草稿':'先录进项']
      const open=initial=>openDesk('sales-desk',{order:r,initial})
      return <tr key={r.line_id}>
        <td><Button kind="link" onClick={()=>open('sale')}>{r.order_no}</Button><b>{r.goods_name}</b>
          <small>{r.client||r.source_client||'客户待核'} · {r.sku||'货号待核'}</small></td>
        <td>{p?<><b>{p.name}</b><small>{[p.spec,p.owner].filter(Boolean).join(' · ')}</small>
          <small>{a.via==='人工确认'?a.via:a.via.replaceAll(' + ','、')+' 匹配'}</small></>:<span className="sub">未能配对<small>原单 · {r.spec||'待核规格'}<br/>{r.barcode||'未提供条码'}</small></span>}</td>
        <td>{a.incoming?<>{a.incoming}<small>{a.supplier}</small>
          <small>{a.recorded?'已登记':a.draft?'进项草稿':a.mapped?'已审映射 · 待收票':a.history?'历史建议 · 未确认':'供方表建议 · 未确认'}</small></>:<span className="sub">待提供进项品名</span>}</td>
        <td>{a.exempt?'无需开票':a.outgoing}<small>{!a.exempt&&a.outgoing===a.ledger?'与台账同名':'台账 · '+a.ledger}</small></td>
        <td><Tag tone={a.queue==='check'?'amber':a.queue==='matched'?'green':'gray'}>{a.label}</Tag>
          <div><Button kind="link" onClick={()=>open(action[0])}>{action[1]}</Button></div></td>
      </tr>
    })}</tbody>
  </table></div>
 </>
}

export function PriceStatus({suggestion:s}){
 if(!s)return null
 const issues=s.review_issues??s.conflicts.concat(s.missing)
 const first=s.conflicts.length?'有差异 · '+s.conflicts[0].replace(/「[^」]*」/g,''):
   s.missing.length?'待补 · '+s.missing.join('、'):issues[0]
 return <small className={'ca-status'+(issues.length?' check':'')} title={issues.join('、')||s.sources.sale}>
   {first||'资料已带入'}{issues.length>1&&' 等 '+issues.length+' 项'}
 </small>
}

const labels={client:'客户',brand:'品牌',platform:'平台',sku:'SKU',supply:'采购价',sale:'销售价'}
export function PriceOrigin({suggestion:s,line,priceLabels,form,initial,reset}){
 if(!s&&!line)return null
 const changed=Object.keys(labels).filter(k=>form[k]!==initial[k])
 const problems=s?.review_issues?.filter(issue=>!issue.startsWith('待补'))??s?.conflicts??[]
 const gaps=Object.entries(labels).filter(([k])=>!String(form[k]??'').trim()).map(([,v])=>v)
 return <section aria-label="核价资料来源" className="ca-origin sd-wide">
   <div className="between">
     <b>{gaps.length?'待补 '+gaps.join('、'):problems.length&&!changed.length?'来源有差异，请核对':changed.length?'已调整 '+changed.length+' 项':'资料已齐，核对后保存'}</b>
     <div className="row">{changed.length>0&&<Button kind="link" onClick={reset}>恢复带入值</Button>}</div>
   </div>
   <small>采购价 · {priceLabels.supply}　销售价 · {priceLabels.sale}</small>
   <details><summary>查看来源</summary><div className="ca-evidence">{Object.entries(labels).map(([k,label])=>{
    const touched=changed.includes(k)
    const missing=!String(form[k]??'').trim()
    return <span key={k} className={missing?'check':''}>{label} · {missing?'待补':priceLabels[k]||(touched?'已修改':s?.sources[k]||'已登记')}</span>
   })}</div></details>
   {!!problems.length&&<p role="alert">{changed.length?'带入时的差异，保存时重新核对 · ':''}{problems.join('。')}</p>}
 </section>
}
