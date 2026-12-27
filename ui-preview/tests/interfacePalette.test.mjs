import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync,readdirSync} from 'node:fs'

const folder=new URL('../src/',import.meta.url)
const source=file=>readFileSync(new URL(file,folder),'utf8')
function channels(hex){
 const raw=hex.length<5?[...hex].map(c=>c+c).join(''):hex
 return raw.match(/../g).slice(0,3).map(c=>parseInt(c,16)/255)
}
function hue([r,g,b]){
 const max=Math.max(r,g,b), min=Math.min(r,g,b), d=max-min, l=(max+min)/2
 if(!d)return [0,0]
 return [((max===r?(g-b)/d:max===g?2+(b-r)/d:4+(r-g)/d)*60+360)%360,d/(1-Math.abs(2*l-1))]
}
function luma(ch){
 return ch.map(c=>c<=.04045?c/12.92:((c+.055)/1.055)**2.4).reduce((v,c,i)=>v+c*[.2126,.7152,.0722][i],0)
}
test('ERP 页面不再以蓝色或紫色作为界面强调色',()=>{
 const files=readdirSync(folder).filter(f=>f.endsWith('.css')).concat('InvoiceOverview.jsx','AgentChart.jsx')
 const unwanted=[]
 for(const f of files){
  for(const m of source(f).matchAll(/#([\da-f]{8}|[\da-f]{6}|[\da-f]{4}|[\da-f]{3})(?![\w-])/gi)){
   const [h,s]=hue(channels(m[1]))
   if(h>180&&h<338&&s>.12)unwanted.push(f+':'+m[0])
  }
 }
 assert.deepEqual(unwanted,[])
})
test('主色按钮、信息标签和次要文字的配色有足够对比度',()=>{
 const css=source('styles.css')
 const tone=name=>channels(css.match(new RegExp('--erp-green-'+name+':#([\\da-f]+);'))[1])
 for(const [fg,bg] of [['action','wash'],['muted','surface'],['chart','surface'],['action',null]]){
  const a=luma(tone(fg)), b=luma(bg?tone(bg):[1,1,1])
  assert.ok((Math.max(a,b)+.05)/(Math.min(a,b)+.05)>=4.5,fg+'/'+bg)
 }
 assert.match(css,/\.tag-amber\{[^}]*#fff2de/)
 assert.match(css,/\.tag-red\{[^}]*#fff0ed/)
})
