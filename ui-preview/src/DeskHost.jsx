import React, {lazy, Suspense} from 'react'
import {Drawer, Button} from './ui.jsx'
import {shift} from './liveModel.js'

// Keep the main workspace small. Secondary panels load only when opened.
const Sales = lazy(()=>import('./SalesDesk.jsx'))
const Monitor = lazy(()=>import('./AdMonitor.jsx'))
const Collections = lazy(()=>import('./CollectionDesk.jsx'))

class DeskBoundary extends React.Component {
  state = {failed:false}
  static getDerivedStateFromError(){return {failed:true}}
  render(){
    if(!this.state.failed)return this.props.children
    return <Drawer title="未能载入业务面板" onClose={this.props.close}>
      <p role="alert">请关闭后重新打开。若系统刚刚更新，请刷新工作台。</p>
      <Button onClick={this.props.close}>返回原页面</Button>
    </Drawer>
  }
}

export function DeskHost({desk,session,close,openDesk,day,adPriority,setAdPriority}){
  const {name,account='',client='',order=null,initial}=desk
  if(!session.desk_access?.includes('/api/'+name))return null
  const props={session,close}
  const collection=session.desk_access.includes('/api/collection-desk')
  const through=desk.through||day
  const observation=through&&through<session.today?shift(through,1):session.today
  return <DeskBoundary key={name} close={close}>
    <Suspense fallback={<Drawer title="正在打开业务面板" onClose={close}><p role="status">正在加载…</p></Drawer>}>
      {name==='sales-desk'?<Sales {...props} order={order} initial={initial} stage={desk.stage} batchScope={desk.batchScope} keyword={desk.keyword} bank={desk.bank}
         onCollection={collection?(client,bill)=>openDesk('collection-desk',{client,initialBill:'应收单号='+bill}):null}/>:
       name==='collection-desk'?<Collections {...props} account={account} client={client} initial={initial} initialDay={desk.initialDay} initialBill={desk.initialBill}
         onSales={session.desk_access.includes('/api/sales-desk')?(line_id,initial)=>openDesk('sales-desk',line_id?{order:{line_id},initial}:{initial:'report'}):null}/>:
       <Monitor {...props} {...{adPriority,setAdPriority}} scopeIds={desk.scopeIds} scopeOwners={desk.scopeOwners} companyId={desk.companyId} scopeLabel={desk.scopeLabel} initialStatus={desk.status} initialKind={desk.reportKind} account={account} client={client} day={desk.through?observation:session.today}
        onCollection={collection?(id,initialDay,client)=>openDesk('collection-desk',{account:id,initialDay,client,initial:'split'}):null}/>}
    </Suspense>
  </DeskBoundary>
}
