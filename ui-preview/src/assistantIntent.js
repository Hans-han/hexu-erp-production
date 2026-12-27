import {shift} from './rebateMath.js'

const numbers=['零','一','二','三','四','五','六','七','八','九']
function numeral(s){
 if(!s)return 0
 if(/^\d+(?:\.\d+)?$/.test(s))return Number(s)
 if(s==='两')return 2
 if(s.includes('十')){
  const [t,u]=s.split('十')
  if(s.split('十').length!==2||t.length>1||u.length>1)return NaN
  return (t?numbers.indexOf(t):1)*10+(u?numbers.indexOf(u):0)
 }
 return s.length===1?numbers.indexOf(s):NaN
}
export function timeRequest(text){
 if(!/每天|每日/.test(text))return null
 const m=text.match(/(?:每天|每日)\s*(早上|上午|下午|晚上)?\s*([0-9一二两三四五六七八九十零]{1,3})(?:[:：]([0-5]\d)(?!\d)|点(半|[0-9一二三四五六七八九十零]{1,3}分?)?)(?![0-9])/)
 if(!m){
  if(/(?:每天|每日).{0,6}[点:：]/.test(text))throw Error('请核对每天的时间，例如每天 09:30。')
  return null
 }
 let h=numeral(m[2]),min=m[3]?Number(m[3]):m[4]==='半'?30:numeral(m[4]?.replace('分',''))
 if(!Number.isInteger(h)||!Number.isInteger(min)||min<0||min>59||h<0||h>23||(m[1]&&(h<1||h>12)))throw Error('请核对时间，建议用每天 09:30。')
 if(m[1])h=h%12+(['下午','晚上'].includes(m[1])?12:0)
 return {time:[h,min].map(n=>String(n).padStart(2,'0')).join(':'),query:text.replace(m[0],'').replace(/^[，,\s]+/,'').trim()}
}
export function navigationIntent(text){
 const q=text.trim().replace(/[。！?？]$/,'')
 if(/^(?:所有|全部|查看|有哪些|我的|可用)?(?:功能|模块|能力)(?:列表|清单|目录|有哪些)?$|^你(能|可以)做什么$/.test(q))return 'list'
 if(q.length>45||/不|别|禁止|提交|修改|删除|转账|回写|推送|批准|开通|授权|成本|毛利|供货价|这批|这些|刚才|今天|今日|昨天|昨日|近\d|前\d/.test(q))return ''
 return /^(?:请|帮我|请帮我)?(?:打开|进入|跳转|切换到|转到|带我去|去|找一下|找|查找)|在哪|怎么进|页面$|模块$/.test(q)||
 /^(广告素材|素材分析|资料空间|销售单|库存|物流工作台|开票池|应收确认|我的客户|账号管理|财务总览|客户与广告|产品管理|报表中心|飞书日报|品名映射|售后工单|销售业绩|经营工作台|老板经营驾驶舱)$/.test(q)?'suggest':''
}
export function isBusinessReview(q){
 return /经营(驾驶舱|概[览况]|情况|怎么样|如何|复盘|得怎么样|异常)|公司(怎么样|经营)|老板日报|有哪些(事情|事)需要我处理|老板看板/.test(q)
}
export function adQuery(text,today,prev){
 const q=text.trim().replace(/\s/g,'')
 const explicit=/广告|千川|推广|首发|优质素材|赠款|素材消耗/.test(q)
 if(/订单|财务|应收|退款|销售额|业绩|核价|销售单|单量|销量/.test(q))return null
 if(explicit&&!/这批|这些|这份|刚才|当前|继续|只看|改成|换成|再看|对比|加上|补上|按此|导出|下载|上周同期/.test(q))prev=null
 if(!explicit&&!(prev&&/下载|导出|excel|对比|不比较|只看|这批|改成|换成|前[一二三四五十\d]|按消耗|超过|上周同期|全部客户|只显示|看全部|昨天|今天|昨日|今日|清除筛选/i.test(q)))return null
 if(/^(?:不要对比|取消对比|不比较)$/.test(q)&&prev)return {...prev,compare:false,exportReady:false,reportTime:undefined}
 if(/成本|毛利|利润|库存|开票|调价|写入|修改|删除|授权|发给|推送|转账|充值|余额|查账|不看|不要|不显示|排除|停用|发送|日报设置|投放计划|[周月]报|趋势|核验|连接/.test(q))return null

 if(/本月|上月|本周|近[一二三四五六七八九十\d]+天|过去|前天|本季度|去年|今年|上周(?!同期)|\d月\d|至|到昨|到今|[<>]|大于|小于|不超过|高于|低于|不满|不少于|以上|以下|按品牌/.test(q))throw Error('这里支持单日客户排行和上周同期对比。请用具体日期或「昨天千川消耗前十」。')
 if(/同比|环比|去年同期/.test(q))throw Error('请指定是否对比上周同期。')
 const dates=q.match(/\d{4}-\d\d-\d\d/g)||[]
 const timeKeys=[...new Set(q.match(/今天|今日|昨天|昨日/g)||[])]
 if(dates.length+timeKeys.length>1)throw Error('请只选择一个业务日，可勾选上周同期对比。')
 const day=dates[0]||(/昨[天日]/.test(q)?shift(today,-1):/今[天日]/.test(q)?today:prev?.day||today)
 if(day<'2000-01-01'||day>today||!Number.isFinite(Date.parse(day))||new Date(day).toISOString().slice(0,10)!==day)throw Error('请核对广告业务日期。')
 const top=q.match(/(?:前|最高的?)([一二三四五六七八九十\d]+)/)
 const limit=top?numeral(top[1]):prev?.limit||10
 if(!Number.isInteger(limit)||limit<1||limit>100)throw Error('排行支持前 1 至 100 个客户。')
 const min=q.match(/超过([一二三四五六七八九十\d]+(?:\.\d+)?)(万)?(?:元|块|的|，|。|$)/)
 if(q.includes('超过')&&!min)throw Error('请把消耗门槛写成「超过10000元」。')
 const cents=min?Math.round(numeral(min[1])*(min[2]?1000000:100)):/只看有消耗/.test(q)?0:prev?.cents??null
 if(cents!==null&&(!Number.isSafeInteger(cents)||cents<0))throw Error('请核对消耗门槛。')
 const quoted=q.match(/[「“"]([^」”"]+)[」”"]/)
 if(/客户[为是]|指定客户|只看客户/.test(q)&&!quoted)throw Error('请用引号标出客户，例如客户「公司全名」。')
 const clear=/全部客户|清除筛选|看全部/.test(q)
 return {day,limit:clear?100:limit,cents:clear?null:cents,customer:clear?'':quoted?.[1]||prev?.customer||'',
   compare:/上周同期|对比/.test(q)||!!prev?.compare,exportReady:/下载|导出|Excel/i.test(q),
   metric:/优质/.test(q)&&!q.includes('首发')?'quality':q.includes('首发')?'first':prev?.metric||'first',
   tags:/素材|优质|首发/.test(q)||!!prev?.tags}
}
export function matchesSelection(result){
 const c=result?.card
 return !!(result?.ref&&c?.kind==='brief'&&c.dim==='明细'&&!c.invoice&&c.proof&&c.rows.length&&c.rows.length<=50)
}
