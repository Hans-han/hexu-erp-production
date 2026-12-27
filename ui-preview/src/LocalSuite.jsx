import React,{lazy,useState} from 'react'
import {IconArrowUpRight,IconChevronRight,IconListCheck,IconBox,IconReceipt,IconChartBar,IconAdjustmentsHorizontal,IconSearch,IconLayoutGrid,IconArrowLeft} from '@tabler/icons-react'
import {Button,Drawer} from './ui.jsx'
import {publishedFeatures,findFeature,isPublishedFeature,featureKeywords,sections,moduleRoute} from './localModules.js'
import './localSuite.css'
const pages={operations:lazy(()=>import('./LocalOperations.jsx')),accounts:lazy(()=>import('./LocalAccounts.jsx')),analytics:lazy(()=>import('./LocalStats.jsx'))}
const icons={operations:IconBox,accounts:IconReceipt,analytics:IconChartBar,all:IconLayoutGrid}
const labels={operations:'销售与运营',accounts:'往来管理与财务报告',analytics:'统计',all:'全部模块'}
export function SuitePicker({structure,initial,close,go,hidden,save,recent,modules}){
 const [area,select]=useState(initial), [edit,toggle]=useState(false),[text,type]=useState('')
 const pending=!!(modules?.loading||modules?.error||modules?.saving)
 const q=text.trim().toLowerCase()
 const visible=publishedFeatures.filter(f=>(area==='all'||f.section===area)&&(edit||!hidden.includes(f.id))&&featureKeywords(f).toLowerCase().includes(q))
 function jump(id){close();go(moduleRoute(id))}
 const adjust=(ids,off)=>save(off?[...new Set([...hidden,...ids])]:hidden.filter(id=>!ids.includes(id)))
 return <Drawer title={edit?'管理模块':labels[area]} subtitle={edit?'按账号保存在当前账套，停用后保留数据。':undefined} className="hx-picker" onClose={close}
  footer={<><span className="sub">{modules?.error?'设置读取失败，请刷新':modules?.loading?'加载设置中…':modules?.saving?'正在保存…':(publishedFeatures.filter(f=>!hidden.includes(f.id)).length)+' / '+publishedFeatures.length+' 已启用'}</span>
   {structure&&!edit&&<Button kind="link" onClick={()=>{close();go({page:'structure'})}}>系统结构</Button>}
   {edit&&<Button disabled={pending} kind="link" onClick={()=>save([])}>全部启用</Button>}
   <Button disabled={pending} kind={edit?'primary':'soft'} onClick={()=>toggle(!edit)}>{edit?<><IconListCheck size={16}/>完成</>:<><IconAdjustmentsHorizontal size={16}/>管理模块</>}</Button></>}>
  <div className="hx-picktop">
   <label><IconSearch size={16}/><input type="search" aria-label="搜索模块" value={text} onChange={e=>type(e.target.value)} placeholder="搜索模块名称"/></label>
   <div>{['all','operations','accounts','analytics'].map(k=><button key={k} aria-pressed={area===k} onClick={()=>{select(k);type('')}}>{k==='accounts'?'财务':k==='all'?'全部':labels[k]}</button>)}</div>
  </div>
  {!edit&&!q&&area==='all'&&recent.some(id=>visible.find(f=>f.id===id))&&<section className="hx-recent"><small>最近打开</small>
   {recent.filter(id=>visible.find(f=>f.id===id)).map(id=><button key={id} onClick={()=>jump(id)}>{findFeature(id).label}</button>)}</section>}
  {sections.map(([key,title,groups])=>{
   const Icon=icons[key],items=visible.filter(f=>f.section===key)
   return !items.length?null:<section key={key} className="hx-module-list">
     {area==='all'&&<h3><Icon size={17}/>{title}</h3>}
     {groups.map(([group])=>{
      const rows=items.filter(f=>f.group===group)
      if(!rows.length)return null
      const on=rows.every(f=>!hidden.includes(f.id))
      return <div className="hx-mgroup" key={group}><h4>{group}
       {edit&&<button disabled={pending} onClick={()=>adjust(rows.map(f=>f.id),on)}>{on?'停用本组':'启用本组'}</button>}</h4>
       <div>{rows.map(f=>edit?<label key={f.id}>{f.label}<input type="checkbox" disabled={pending} role="switch" checked={!hidden.includes(f.id)} onChange={e=>adjust([f.id],!e.target.checked)}/></label>:
        <button key={f.id} onClick={()=>jump(f.id)}>{f.label}<IconArrowUpRight size={15}/></button>)}</div></div>
     })}
   </section>
  })}
  {!visible.length&&<div className="empty">{q?'未找到对应模块':edit?'暂无模块':'当前分组均已停用，可在管理模块中启用。'}</div>}
 </Drawer>
}
export default function LocalSuite({route,go,session,show,hidden,save,back}){
 const info=findFeature(route.view)
 if(!info)return null
 const Page=pages[info.section]
 const neighbors=publishedFeatures.filter(f=>f.section===info.section&&f.group===info.group&&f.id!==info.id&&!hidden.includes(f.id))
 return <div className="hx-suite stack">
  <div className="hx-trail">
   <button aria-label="返回上一页" onClick={back}><IconArrowLeft size={16}/></button>
   <button onClick={()=>show(info.section)}><IconLayoutGrid size={16}/>{info.title}</button>
   <IconChevronRight size={14}/><span>{info.id==='analysis'?info.label:info.group}</span>
   <div>{neighbors.map(f=><button key={f.id} onClick={()=>go(moduleRoute(f.id))}>{f.label}</button>)}</div>
  </div>
  {hidden.includes(info.id)?<section className="panel stack panel-body"><h2>{info.label}已停用</h2><p className="sub">启用后可继续查看，原有记录保留。</p><div><Button kind="primary" onClick={()=>save(hidden.filter(id=>id!==info.id))}>启用此模块</Button></div></section>:
    <Page key={info.id} feature={info.label} go={go} data={{session,lookup:info.id==='order-center'?route.lookup:null}} openFeature={name=>{const target=findFeature(name);if(isPublishedFeature(target?.id))go(moduleRoute(target.id))}}/>}
 </div>
}
