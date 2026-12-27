/* Render the real packing form with isolated props. No persistent bundle or DOM. */
const assert=require('node:assert/strict'),path=require('node:path'),fs=require('node:fs'),Module=require('node:module')
const React=require('react'),{renderToStaticMarkup}=require('react-dom/server')
const {transformSync}=require('esbuild')
const entry=path.join(__dirname,'../src/OrderWork.jsx')
const mod=new Module(entry,module)
mod.filename=entry
mod.paths=module.paths
mod.require=name=>{
 if(name==='./ui.jsx')return {Tag:'span',Button:'button'}
 if(name==='./localOrderFlow.js')return {isPlan:()=>false}
 return require(name)
}
mod._compile(transformSync(fs.readFileSync(entry,'utf8'),{loader:'jsx',format:'cjs'}).code,entry)
const render=(overrides,stale=false,feature='自发货管理')=>renderToStaticMarkup(React.createElement(mod.exports.OrderFields,
 {feature,stale,row:{audit_status:'已审核',logistics_status:'待发货',logistics_evidence:'current',packing_hold:'',...overrides}}))
const historical={logistics_evidence:'historical',logistics_observed_at:'2026-12-25 08:20:00',
 packing_hold:'仅有历史物流凭据',shipping_hold:'仅有历史物流凭据',candidate:false}
assert.match(render({}),/备货完成/)
for(const form of [render(historical),render({logistics_evidence:'not_collected'}),render({},true)]){
 assert.doesNotMatch(form,/备货完成|自发货备货/)
 assert.match(form,/转仓库核对/)
}
for(const feature of ['自发货管理','订单标发']){
 const form=render(historical,false,feature)
 assert.match(form,/历史物流凭据/)
 assert.match(form,/2026-12-25 08:20/)
}
