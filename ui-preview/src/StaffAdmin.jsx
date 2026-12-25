import React,{useState} from 'react'
import {unifiedAdmin} from './moduleAccess.js'
import {Button,Drawer,Tag} from './ui.jsx'
import {api,post,useRead} from './liveApi.js'
import StaffAdScope,{scopePath,verifyScope} from './StaffAdScope.jsx'
import './staffAdmin.css'
import {StaffReportCheck} from './FeishuReports.jsx'

const path='/api/staff'
const roles={
  viewer:'内部只读',
  sales:'销售 · 不可见成本',
  operations:'运营',
  finance:'财务',
  editor:'通用编辑'
}
const sampleHint='默认开放全部业务模块。员工不能新建、停用或管理其他账号。'
const hints={
  ad_scoped:'创建后不显示任何客户。再点「广告范围」分配客户或单个账户，仅开放受限广告查询。',
  viewer:'查看岗位开放的数据，不能认领应收或录入核销。',
  sales:'仅查看本人订单和业绩，供货价、进项票、成本和毛利不可见。默认按登录名匹配负责人。保存后可在「销售范围」设置负责人和平台。',
  operations:'可维护开团排期、登记售后、认领应收并记录跟进。需要隐藏成本时请选择销售岗位。',
  finance:'负责价格、开票、应收核定和凭证核销。可查看所有负责人的跟进提醒。',
  editor:'兼有订单、库存台账及部分收付款操作权限。需要隐藏成本时请选择销售岗位。'
}
const actions={salesScope:'销售范围',modules:'模块权限',scope:'广告范围',create:'新建员工',edit:'姓名与岗位',reset:'重置密码',disable:'停用账号',enable:'启用账号'}
const roleTitle=(r,sample=false)=>r.name.toLowerCase()==='preview'?'共享账号':r.ad_scoped?'限定广告范围':
  sample&&r.role==='editor'?'全业务员工':roles[r.role]||({admin:'管理员',customer:'外部客户'})[r.role]||r.role
const locked=r=>r.reserved||r.role==='admin'||r.role==='customer'||r.name.toLowerCase()==='preview'

// The directory retains the stored role for version checks, edits and future use.
const activeAdmin=r=>r.unified_admin===true&&!!r.enabled&&!r.ad_scoped&&r.role!=='customer'&&r.role!=='sales'
const accessTitle=(r,sample)=>activeAdmin(r)?'管理员':roleTitle(r,sample)

const filters=[
  ['已启用',r=>r.enabled],['已停用',r=>!r.enabled],
  ['个人账号',r=>!locked(r)],['保留账号',r=>locked(r)],
  ['已绑飞书',r=>r.account?.bound],['已订阅日报',r=>r.account?.daily],
  ['已订阅周报',r=>r.account?.delivery?.weekly],['已订阅月报',r=>r.account?.delivery?.monthly],
  ['飞书推送待核',r=>r.account?.delivery?.alert],
  ['待交接',r=>!r.enabled&&r.account?.open_receivables>0]
]
const protectedName=value=>value?.replace(/1[3-9]\d{9}/g,v=>v.slice(0,3)+'****'+v.slice(-4))
function AccountInfo({member,onHandoff}){
  const {account,enabled,name}=member
  const shared=activeAdmin(member)&&name.toLowerCase()==='preview'
  if(!account)return <small>飞书及交接状态暂不可用</small>
  const {bound,daily,daily_time,history,open_receivables:count}=account
  return <>
    <div className="row">
      {shared?<small>共享账号不支持个人飞书绑定和报表订阅</small>:
        <small>{bound?'已绑飞书':'未绑飞书'} · {daily?'已订阅日报 '+(daily_time||''):'未订阅日报'}</small>}
      {count>0&&!enabled&&<Tag tone="amber">待交接 {count} 笔</Tag>}
    </div>
    <div className="staff-checks"><StaffReportCheck account={account}/>
    <details>
      <summary>应收交接与最近操作</summary>
      <div className="between staff-assigned">
        <span>{count==null?'未结应收数量暂不可用':'未结应收 '+count+' 笔'}</span>
        {count>0&&onHandoff&&<Button kind="link" onClick={()=>onHandoff(name)}>去应收池交接</Button>}
      </div>
      {history?.length?history.map(({action,actor,at},i)=>
        <div className="between staff-event" key={i}>
          <span>{action} · {protectedName(actor)||'系统'}</span><time>{at}</time>
        </div>):<small>暂无操作记录</small>}
    </details></div>
  </>
}

const modulePath=path+'/modules'
const moduleNames={
  ads:'客户与广告',trade:'分销与库存',finance:'财务',sales:'销售与开票',
  collection:'应收跟进',feishu:'飞书日报',assistant:'业务助手'
}
const salesNames={sales:'我的订单与开票申请（必选）',collection:'应收跟进',performance:'我的业绩',after:'售后工单办理',orders_excel:'订单导出',order_assistant:'业务助手 · 本人订单',my_products:'产品管理',crosscheck:'订单校对',materials:'个人资料空间',sales_follow:'客户跟进与订单进度',my_clients:'客户档案',my_quotes:'销售报价单',repurchase:'复购提醒'}
const canSetModules=r=>!locked(r)&&!r.ad_scoped&&r.available_modules?.length>0&&
  (r.modules===null||Array.isArray(r.modules))
const sameModules=(a,b)=>a===b||(Array.isArray(a)&&Array.isArray(b)&&
  a.length===b.length&&a.every(key=>b.includes(key)))

function Choices({available,selected,update}){
  const seller=available.includes('order_assistant')
  return (
      <div className="staff-modules">
        {available.map(key=>
          <label className="staff-ack" key={key}>
            <input type="checkbox" disabled={seller&&key==="sales"} checked={selected.includes(key)} onChange={e=>
              update(available.filter(k=>k===key?e.target.checked:selected.includes(k)))}/>
            {(seller?salesNames:moduleNames)[key]||key}
          </label>)}
      </div>
  )
}

function SalesScopeEditor({member,save,cancel,busy}){
  const original=member.sales_scope
  const [owner,change]=useState(original.owner)
  const [text,setText]=useState(original.platforms.join('，'))
  const [error,fail]=useState('')
  const platforms=text.split(/[,，、\n]/).map(p=>p.trim()).filter(Boolean)
  const updated={owner:owner.trim(),platforms}
  const changed=member.order_pool||original.owner!==updated.owner||!sameModules(original.platforms,platforms)
  async function submit(e){
    e.preventDefault()
    if(!changed||busy)return
    if(!updated.owner)return fail('请填写负责人名称')
    if(text.trim()&&!platforms.length)return fail('请填写有效平台名或清空平台范围')
    if(new Set(platforms).size!==platforms.length)return fail('请删除重复平台')
    fail('')
    try{
      await save(modulePath,{username:member.name,version:member.version,sales_scope:updated})
    }catch(err){
      fail(err.status===400?err.message:'未确认保存结果，请返回列表重新核对。')
    }
  }
  return <form className="staff-form" onSubmit={submit}>
    <h3>销售范围 · {protectedName(member.name)}</h3>
    <fieldset disabled={busy}>
      {member.order_pool&&<p>当前可查看共享池全部订单。保存后将退出共享池，仅显示指定负责人订单。</p>}
      <label>销售负责人
        <input required maxLength={120} list="sales-owner-names" value={owner} onChange={e=>change(e.target.value)}/>
      </label>
      <datalist id="sales-owner-names">
        {[...new Set([member.name,member.display_name,original.owner].filter(Boolean))].map(v=><option value={v} key={v}/>)}
      </datalist>
      <small>和订单上的负责人完全一致。优先匹配 ERP 已确认归属，其次匹配吉客云销售员。未归属订单不会显示。</small>
      <label>限定销售平台（选填）
        <input value={text} placeholder="例如 抖音，天猫" maxLength={3630} onChange={e=>setText(e.target.value)}/>
      </label>
      <small>多个平台用逗号分隔。填写后，仅显示本人在指定平台的订单，平台待确认的订单暂不显示。</small>
      <p className="staff-hint">可见范围　{updated.owner||'待填写'} · {platforms.join('、')||'本人全部平台'}</p>
      {error&&<p role="alert">{error}</p>}
      {changed&&<small>保存后该销售账号需重新登录。</small>}
      <div className="row">
        <Button type="submit" kind="primary" disabled={!changed||busy}>保存销售范围</Button>
        <Button onClick={cancel}>返回列表</Button>
      </div>
    </fieldset>
  </form>
}

function ModuleEditor({sample,member,save,cancel,busy}){
  const {available_modules:available,modules:original,name,version}=member
  const [modules,setModules]=useState(original)
  const [error,fail]=useState('')
  const selected=modules??available
  const update=value=>{setModules(value);fail('')}
  const changed=!sameModules(original,modules)
  const onlyAds=selected.length===1&&selected[0]==='ads'
  const submit=async e=>{
    e.preventDefault()
    if(busy||!changed||!selected.length||onlyAds)return
    fail('')
    try{await save(modulePath,{username:name,version,modules})}
    catch(err){
      fail(err.status===409?'账号已变化，请返回列表核对后重试':
        err.status===403?'当前账号无权修改模块权限':
        err.status===400?'所选模块不适用于此账号，请返回列表重新选择':
        '未确认保存结果，请返回列表核对权限。')
    }
  }
  return <form className="staff-form" onSubmit={submit}>
    <h3>模块权限 · {protectedName(name)}</h3>
    <fieldset disabled={busy}>
      <div className="between">
        <span>{roleTitle(member,sample)} · {modules===null?'继承岗位':'自定义'} · {selected.length}/{available.length}</span>
        <Button disabled={modules===null} onClick={()=>update(null)}>恢复岗位默认</Button>
      </div>
      <p className="staff-hint">{member.order_pool?'共享订单池 · 隐藏成本。业绩与催款仍按本人归属。':member.role==='sales'?'仅本人负责的订单，始终隐藏成本。负责人和平台请在「销售范围」中设置。恢复默认会勾选以下全部功能。':'取消勾选可缩减该员工的权限。恢复默认并保存后，账号将跟随岗位开放全部可用模块。勾选客户与广告不会自动开放千川数据。只需查看指定客户时，请使用「广告范围」。'}</p>
      <Choices {...{available,selected,update}}/>
      {changed&&selected.length>0&&<p className="staff-warning">
        保存后将结束该员工的现有登录会话。
        {(original??available).includes('feishu')&&!selected.includes('feishu')&&'移除飞书日报会解绑个人飞书并关闭订阅。'}
      </p>}
      {onlyAds&&<p role="alert">请再选一个业务模块，或返回账号列表分配广告范围。</p>}
      {changed&&selected.includes('feishu')&&!selected.includes('ads')&&<p className="staff-warning">没有广告权限时无法接收广告日报，已有广告订阅也会关闭。</p>}
      {!selected.length&&<p role="alert">请至少选择一个模块。</p>}
      {error&&<p role="alert">{error}</p>}
      <div className="row">
        <Button type="submit" kind="primary" disabled={busy||!changed||!selected.length||onlyAds}>{busy?'正在核对保存结果…':'保存模块权限'}</Button>
        <Button onClick={cancel}>返回列表</Button>
      </div>
    </fieldset>
  </form>
}

function Editor({sample,unified,editing,save,cancel,busy,onHandoff}){
  const {action,member}=editing
  const [role,setRole]=useState(member?.role||(sample?'editor':'viewer'))
  const [failure,fail]=useState('')
  const create=action==='create', edit=action==='edit'
  const [custom,customize]=useState(null)
  const options=Object.keys(moduleNames).filter(k=>role!=='viewer'||!['sales','collection'].includes(k))
  const password=create||action==='reset'
  const toggle=action==='enable'||action==='disable'
  const roleChanged=edit&&role!==member.role
  const preset=unified&&roleChanged&&role!=='sales'&&Array.isArray(member.modules)?member.modules:null
  const kept=preset?.filter(k=>options.includes(k))
  const incompatible=!!preset&&!kept.some(k=>k!=='ads')
  const submit=async e=>{
    e.preventDefault()
    if(busy||incompatible)return
    fail('')
    const form=e.currentTarget
    const values=new FormData(form)
    const username=create?values.get('username').trim():member.name
    if(!username||/[\p{C}]/u.test(username))return fail('请填写有效的登录名')
    if(create&&username.toLowerCase()==='preview')return fail('请为员工使用独立的登录名')
    const body={username}
    if(member)body.expected_version=member.version
    if(edit||create){
      const display=values.get('display_name').trim()
      if(create||display!==member.display_name)body.display_name=display
      if(create&&role==='ad_scoped')Object.assign(body,{role:'viewer',kind:'ad_scoped'})
      else if(create||roleChanged)body.role=role
      if(edit&&!roleChanged&&body.display_name===undefined)return fail('姓名和岗位均未修改')
    }
    if(create&&custom&&role!=='ad_scoped'){
      if(!custom.some(k=>k!=='ads'))return fail('请至少选择一个广告以外的业务模块')
      body.modules=custom
    }
    if(password){
      if(values.get('password')!==values.get('repeat'))return fail('两次输入的密码不一致')
      body.operation=action
      body.password=values.get('password')
      form.elements.password.value=''
      form.elements.repeat.value=''
    }
    if(toggle)body.enabled=action==='enable'
    try{await save(path+(password?'/credentials':toggle?'/status':''),body)}
    catch(err){
      const safe=err.status===400||err.status===403
      fail(safe&&!(body.password&&err.message.includes(body.password))?err.message:
        err.status===409?(create?'登录名已存在，请更换或返回核对':'资料已变化，请返回列表核对后重试'):
        '未确认提交结果，请返回列表核对账号，切勿重复提交。')
    }
  }
  return <form className="staff-form" onSubmit={submit} autoComplete="off">
    <h3>{unified&&edit?'姓名与预设岗位':actions[action]}{member&&' · '+protectedName(member.name)}</h3>
    <fieldset disabled={busy}>
      {create&&<label>登录名<input name="username" required maxLength={64} autoComplete="off" placeholder="创建后不可更改"/></label>}
      {(edit||create)&&<>
        <label>姓名或显示名<input name="display_name" defaultValue={member?.display_name||''} maxLength={64} placeholder="选填，便于识别负责人"/></label>
        <label>{unified?'账号类型及预设岗位':'岗位'}<select aria-label="岗位" value={role} onChange={e=>{setRole(e.target.value);customize(null)}}>
          {create&&<option value="ad_scoped">限定广告范围 · 投放账号，初始无账户授权</option>}
          {Object.entries(roles).map(([value,text])=><option key={value} value={value}>{unified&&value!=='sales'?'内部员工 · 预设'+text:sample&&value==='editor'?'全业务员工':text}</option>)}
        </select></label>
        {unified&&role!=='ad_scoped'&&role!=='sales'?<p className="staff-warning">
          {create?'新员工将获得全部管理员权限，包括财务和员工账号管理。':'统一模式下，此岗位在启用时拥有全部管理员权限。'}预设岗位在关闭统一模式后生效。
        </p>:<p className="staff-hint">{sample&&role==='editor'?sampleHint:hints[role]}</p>}
        {incompatible?<p role="alert">所选预设岗位与已有自定义模块不兼容，请保留原岗位或改选其他预设岗位。</p>:
          preset&&kept.length<preset.length&&<p className="staff-warning">保存后会从原预设中移除{preset.filter(k=>!kept.includes(k)).map(k=>moduleNames[k]).join('、')}。统一模式下仍有管理员权限。</p>}
        {create&&!unified&&role!=='ad_scoped'&&role!=='sales'&&<fieldset>
          <legend>模块权限 · {custom?'自定义':'继承岗位'}</legend>
          <Choices available={options} selected={custom??options} update={customize}/>
          {custom&&<Button onClick={()=>customize(null)}>恢复岗位默认</Button>}
          <small>切换岗位会恢复该岗位的默认权限。广告数据仍按客户范围授权。</small>
        </fieldset>}
      </>}
      {password&&<>
        <label>{create?'初始密码':'新密码'}<input name="password" type="password" required minLength={12} maxLength={256} autoComplete="new-password" placeholder="12 至 256 个字符"/></label>
        <label>确认密码<input name="repeat" type="password" required minLength={12} maxLength={256} autoComplete="new-password"/></label>
      </>}
      {(action==='disable'||action==='reset')&&<p className="staff-warning">{actions[action]}会解除飞书绑定并停止日报推送。恢复使用时需重新绑定并检查订阅设置。</p>}
      {action==='disable'&&<>
        <p>停用后无法登录，未结应收不会自动转派。请到应收池核对交接。</p>
        <AccountInfo member={member} onHandoff={busy?null:onHandoff}/>
      </>}
      {action==='enable'&&(unified&&!member.ad_scoped&&member.role!=='sales'?
        <p className="staff-warning">重新启用后，该员工将获得全部管理员权限，包括财务和员工账号管理。</p>:
        <p>恢复登录权限，保留原岗位「{roleTitle(member,sample)}」。</p>)}
      {member&&(toggle||roleChanged||password)&&<label className="staff-ack">
        <input type="checkbox" required key={action+role}/>
        {action==='enable'?'确认允许该员工重新登录':'已核对账号，确认立即结束该员工的现有登录会话'}
      </label>}
      {failure&&<p role="alert">{failure}</p>}
      <div className="row">
        <Button type="submit" kind="primary" disabled={busy||incompatible}>
          {busy?'正在核对保存结果…':create?'创建账号':edit?'保存修改':'确认'+actions[action]}
        </Button>
        <Button onClick={cancel}>返回列表</Button>
      </div>
    </fieldset>
  </form>
}

function StaffPanel({sample,unified,username,close,onHandoff}){
  const [filter,setFilter]=useState('')
  const [position,setPosition]=useState('')
  const clearFilters=()=>{change('');setFilter('');setPosition('')}
  const [term,change]=useState('')
  const [editing,select]=useState(null)
  const changed=React.useRef(false)
  const [notice,tell]=useState('')
  const [busy,wait]=useState(false)
  const [receipt,refresh]=useState(null)
  const {data,loading,error,retry,stale}=useRead(path,{auto:true,paused:!!editing||busy})
  const members=(data&&data===receipt?.base?receipt.current:data)?.rows||[]
  const q=term.trim().toLowerCase()
  const matches=filters.find(([label])=>label===filter)?.[1]
  const shown=members.filter(r=>(!position||accessTitle(r,sample)===position)&&(!matches||matches(r))&&[r.name,r.display_name,accessTitle(r,sample),roleTitle(r,sample),r.enabled?'已启用':'已停用']
    .some(t=>t?.toLowerCase().includes(q)))
  const choose=(action,member)=>{changed.current=false;tell('');select({action,member})}
  const cancel=()=>{select(null);retry()}
  const save=async (endpoint,body)=>{
    wait(true)
    try{
      const result=await post(endpoint,body)
      if(endpoint===scopePath)verifyScope(await api(scopePath),editing.member,body,result)
      const current=await api(path)
      const saved=current.rows.find(r=>r.name===body.username)
      if(!saved||(editing.member&&saved.user_id!==editing.member.user_id)||
         ('modules' in body&&!sameModules(body.modules,saved.modules))||
         (body.sales_scope&&(!result.ok||saved.role!=='sales'||saved.sales_scope?.owner!==body.sales_scope.owner||
            !sameModules(body.sales_scope.platforms,saved.sales_scope.platforms)))||
         (body.kind==='ad_scoped'&&!saved.ad_scoped)||
         (endpoint===scopePath&&(!!saved.ad_scoped!==body.restricted||saved.role!==editing.member.role))||
         (body.role&&(saved.role!==body.role||body.role==='sales'&&saved.unified_admin))||
         ('display_name' in body&&saved.display_name!==body.display_name)||
         ('enabled' in body&&!!saved.enabled!==body.enabled)||
         (body.operation&&result.ok!==true)||
         (body.operation==='reset'&&saved.version===body.expected_version))throw Error()
      refresh({base:data,current})
      tell(protectedName(body.username)+' · '+actions[editing.action]+'已完成')
      clearFilters()
      select(null)
    }finally{wait(false)}
  }
  return <Drawer title="员工账号" className="staff-admin" canLeave={()=>!busy&&(!editing||!changed.current||window.confirm('员工账号的修改还未保存，确定离开吗？'))} onClose={()=>{if(!busy)close()}}
    subtitle={unified?'统一管理员模式 · 销售岗位独立授权':sample?'本机演练 · 新员工默认开放全部业务模块，只有管理员可以管理账号':'管理员专用 · 每位员工使用独立的登录名'}>
    {loading&&<p role="status">正在读取员工账号…</p>}
    {error&&<p role="alert">{error} <Button onClick={retry}>重试</Button></p>}
    {stale&&<small role="status">账号列表暂未更新，显示上次记录。</small>}
    {editing?<div onChangeCapture={()=>{changed.current=true}}>{editing.action==='modules'?<ModuleEditor sample={sample} member={editing.member} {...{save,cancel,busy}}/>:
      editing.action==='salesScope'?<SalesScopeEditor member={editing.member} {...{save,cancel,busy}}/>:
      editing.action==='scope'?<StaffAdScope member={editing.member} {...{save,cancel,busy,unified}}/>:<Editor sample={sample} {...{editing,save,cancel,busy,onHandoff,unified}}/>}</div>:data&&<div className="stack">
      {unified&&<details className="staff-hint">
        <summary><strong>已获管理员权限 {members.filter(activeAdmin).length} 个 · 共 {members.length} 个账号</strong> · 权限说明</summary>
        <p>销售岗位只开放销售工作台，不能查看成本。其他已启用的内部员工和共享账号 preview 均可管理财务、开票和员工账号。停用账号、外部客户和限定广告账号不受影响。</p>
        <p>个人飞书绑定及订阅需本人登录。企业接入需个人管理员。双人审批仍需另一账号复核。</p>
      </details>}
      <div className="row staff-filters">
        <input type="search" placeholder="登录名、姓名或岗位" aria-label="搜索员工账号" value={term}
          autoComplete="off" onChange={e=>change(e.target.value)}/>
        <select aria-label="筛选账号" value={filter} onChange={e=>setFilter(e.target.value)}>
          <option value="">全部账号 · {members.length}</option>
          {filters.map(([label,test])=><option key={label} value={label}>{label} · {members.filter(test).length}</option>)}
        </select>
        <select aria-label={unified?'筛选权限':'筛选岗位'} value={position} onChange={e=>setPosition(e.target.value)}>
          <option value="">{unified?'全部权限':'全部岗位'}</option>
          {[...new Set(members.map(m=>accessTitle(m,sample)))].map(title=><option key={title}>{title}</option>)}
        </select>
        {(term||filter||position)&&<Button kind="link" onClick={clearFilters}>清空筛选</Button>}
        <Button kind="primary" onClick={()=>choose('create')}>新建员工</Button>
      </div>
      <small>飞书状态来自 ERP 记录，订阅不代表送达。时间均为北京时间。</small>
      {notice&&<p role="status" className="staff-hint">{notice}</p>}
      <section>
        <div className="between"><h3>账号列表 · {shown.length}</h3><small>共 {members.length} 个账号</small></div>
        {shown.map(r=><article key={r.user_id} aria-label={protectedName(r.name)}>
          <div className="between">
            <div><b>{protectedName(r.display_name||r.name)}</b>{r.display_name&&<small> · {protectedName(r.name)}</small>}</div>
            <div className="row"><Tag>{accessTitle(r,sample)}</Tag><Tag tone={r.enabled?'green':'amber'}>{r.enabled?'已启用':'已停用'}</Tag></div>
          </div>
          {activeAdmin(r)&&r.role!=='admin'&&<small>{r.name.toLowerCase()==='preview'?'共享账号 · 管理操作记录在 preview 名下':'统一权限 · 原岗位 '+roleTitle(r,sample)}</small>}
          {(!unified||r.role==='sales')&&canSetModules(r)&&<small>{r.modules===null?'继承岗位权限':
            '自定义模块 · '+r.modules.map(k=>(r.role==='sales'?salesNames:moduleNames)[k]||k).join('、')}</small>}
          {r.order_pool&&<small>共享订单池 · 全部平台</small>}{r.role==='sales'&&r.sales_scope&&!r.order_pool&&<small>负责人　{protectedName(r.sales_scope.owner)} · {r.sales_scope.platforms.join('、')||'本人全部平台'}</small>}
          <AccountInfo member={r} onHandoff={onHandoff}/>
          {locked(r)?<small>{r.name.toLowerCase()==='preview'?(unified?'共享账号由主机维护。':'共享账号保留原开团权限，不能认领、核价或核销。'):
            r.role==='admin'||r.reserved?'由主机维护，不能在此更改。':'外部客户不能在此分配员工权限。'}</small>:
          unified&&r.name===username?<small>当前登录账号，请由另一位管理员维护。</small>:
            <div className="row">{[...(r.ad_scoped?[]:['edit']),...((!unified||r.role==='sales')&&canSetModules(r)?['modules']:[]),...(r.enabled&&r.role==='sales'&&r.sales_scope?['salesScope']:[]),...(r.enabled&&r.role!=='sales'?['scope']:[]),'reset',r.enabled?'disable':'enable'].map(a=>
              <Button kind={a===(r.ad_scoped?'scope':'edit')?'soft':'plain'} key={a} onClick={()=>choose(a,r)}>{unified&&a==='edit'?'姓名与预设岗位':actions[a]}</Button>)}</div>}
        </article>)}
        {!shown.length&&<p className="empty">没有找到对应账号</p>}
      </section>
      <details><summary>{unified?'销售权限及其他岗位预设':'岗位权限说明'}</summary>{Object.entries(roles).map(([key,label])=>
        <p key={key}><strong>{sample&&key==='editor'?'全业务员工':label}</strong>　{sample&&key==='editor'?sampleHint:hints[key]}</p>)}
        <p><strong>限定广告范围</strong>　{hints.ad_scoped}</p>
        <small>广告账户、数据源与双人审批另受授权和账套设置限制。管理员岗位由主机维护。</small>
      </details>
    </div>}
  </Drawer>
}

export default function StaffAdmin({session,close,onHandoff}){
  return session?.role==='admin'&&!session.ad_scoped&&!session.ai_reader?<StaffPanel username={session.username} unified={unifiedAdmin(session)} sample={session.localContext==='sample'} key={session.username} close={close} onHandoff={onHandoff}/>:null
}
