import {defineConfig} from 'vite'
import react from '@vitejs/plugin-react'
import {fileURLToPath} from 'node:url'
import {checkReceiptSamples} from './scripts/receipt-samples.mjs'

const src=name=>fileURLToPath(new URL('./src/'+name,import.meta.url))
export default defineConfig(({mode})=>{
  const fixture=mode==='regression'
  const acceptance=mode==='acceptance'
  const outDir=fixture?'test-build':acceptance?'web-acceptance':'web'
  return {
    define:{__RECEIPT_SAMPLES__:JSON.stringify(acceptance)},
    base:'/api/ui-preview/',
    plugins:[react(),!fixture&&checkReceiptSamples(acceptance),fixture&&{name:'isolated-test-browser',transformIndexHtml:{order:'pre',handler:html=>html.replace('/src/main.jsx','/tests/fixture.jsx')}}],
    resolve:{alias:fixture?{}:{
      './model.js':src('liveModel.js'),
      './reporting.js':src('liveReporting.js'),
      './Overview.jsx':src('LiveOverview.jsx'),
    }},
    build:{rollupOptions:{output:{manualChunks:{react:['react','react-dom/client','react/jsx-runtime']},chunkFileNames:'assets/index-[hash].js',assetFileNames:'assets/index-[hash][extname]'}},outDir,sourcemap:false},
    server:{host:'127.0.0.1'},
    preview:{host:'127.0.0.1'}
  }
})
