import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {chromium} from 'playwright-core'

const source=readFileSync(new URL('../../static/trade.js',import.meta.url),'utf8')
const css=readFileSync(new URL('../../static/workspace.css',import.meta.url),'utf8')
const tableHead=source.match(/table\((\[[^\n]+?\]), body\)\+'<\/div>'\+\(ledgerHtml/)[1]
const columns=JSON.parse(tableHead.replaceAll("'",'"'))
const values=['测试商品','测试规格','仓库','个','100','24','5','71']
assert.equal(columns.length,values.length)
const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true})
try {
 const page=await browser.newPage({viewport:{width:390,height:720}})
 await page.setContent('<style>'+css+'</style><div id="app"><div class="tr-warehouse"><table><thead><tr>'+
  columns.map(v=>'<th>'+v+'</th>').join('')+'</tr></thead><tbody><tr>'+
  values.map(v=>'<td>'+v+'</td>').join('')+'</tr></tbody></table></div></div>')
 const body=page.locator('.tr-warehouse tbody td')
 const labelOf=node=>getComputedStyle(node,'::before').content
 for(let i=3;i<columns.length;i++){
  assert.equal(await body.nth(i).evaluate(labelOf),JSON.stringify(columns[i]))
  assert.equal(await body.nth(i).textContent(),values[i])
 }
 assert.deepEqual(columns.slice(5),['锁定','渠道预留','正品可用'])
 await page.setViewportSize({width:1000,height:720})
 assert.equal(await body.nth(5).evaluate(labelOf),'none')
 console.log('PASS: 旧版库存手机卡片与桌面列头一致，锁定 24／渠道预留 5／正品可用 71')
} finally {
 await browser.close()
}
