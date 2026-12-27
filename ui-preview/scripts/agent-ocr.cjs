// The offline Chinese model includes Latin characters. No URL, disk cache or model download.
const {createWorker}=require('tesseract.js')
const path=require('node:path'),fs=require('node:fs')
async function run(){
 const buf=fs.readFileSync(0)
 if(!buf.length||buf.length>2097152)throw Error()
 const langPath=path.join(__dirname,'..','node_modules','@tesseract.js-data','chi_sim','4.0.0_best_int')
 const worker=await createWorker('chi_sim',1,{langPath,cacheMethod:'none',gzip:true})
 try{
  const {data}=await worker.recognize(buf)
  process.stdout.write(data.text.slice(0,12000))
 }finally{await worker.terminate()}
}
run().catch(()=>{process.exitCode=1})
