// Per-day directory built only from the authenticated agency response.
import {timestamp, millis, shift, calculatePeriods} from './rebateMath.js'
export {shift, manualTrial} from './rebateMath.js'

const ID_RE = /^[1-9]\d*$/;
const INVALID_MSG = '千川数据格式无效';
const verified = row => Boolean(row?.customerName && !row.mismatch);

export let FIRST_DAY = '';
export let LAST_DAY = '';
export let clients = [];
export let accountList = [];
export let allIds = [];

let exportWindows = new Map();
export function adCapture(day) {
  return exportWindows.get(day) || ''
}

let dayIndex = new Map();
let selectedDay = null;
let selectedRecords = null;

function isPlainObject(value) {
  return Object.prototype.toString.call(value) === '[object Object]';
}

function isValidDay(day) {
  return Number.isFinite(timestamp(day)) && !day.startsWith('0000');
}

function clearState(fallbackDay = '') {
  exportWindows.clear();
  dayIndex = new Map();
  selectedDay = null;
  selectedRecords = null;
  FIRST_DAY = fallbackDay;
  LAST_DAY = fallbackDay;
  clients = [];
  accountList = [];
  allIds = [];
}

export function initializeAds(payload, fallbackDay = '', {background=false}={}) {
  // Build and validate the whole day index before replacing a working snapshot.
  const previousDay = selectedDay;
  function fail() {
    if (!background) clearState('');
    throw new Error(INVALID_MSG);
  }
  if (typeof fallbackDay !== 'string' || (fallbackDay !== '' && !isValidDay(fallbackDay))) {
    fail();
  }

  if (payload === null) {
    clearState(fallbackDay);
    selectAdsDay(LAST_DAY);
    return;
  }

  if (!isPlainObject(payload) || payload.source !== 'qianchuan_agent' || !isPlainObject(payload.days)) {
    fail();
  }

  const nextDayIndex = new Map();
  let snapshotSum = 0;
  let firstDay = '';
  let lastDay = '';

  for (const [day, rows] of Object.entries(payload.days)) {
    if (!isValidDay(day) || !Array.isArray(rows)) fail();
    if (rows.length === 0) continue;

    const records = new Map();
    const dayCompanies = new Map();
    const counts = new Map();
    const ambiguous = new Set();
    let missing = 0;
    let mismatches = 0;
    let unmapped = 0;
    let sum = 0;

    for (let i = 0; i < rows.length; i++) {
      const row = rows[i];
      if (!Array.isArray(row) || row.length !== 6) fail();

      const [advertiserId, advertiserName, companyId, customerName, costCents, mismatch] = row;
      if (typeof advertiserId !== 'string' || !ID_RE.test(advertiserId) || records.has(advertiserId)) fail();
      if (typeof advertiserName !== 'string') fail();
      if (typeof companyId !== 'string' || !ID_RE.test(companyId)) fail();
      if (typeof customerName !== 'string') fail();
      if (typeof mismatch !== 'boolean') fail();

      let cost = null;
      if (costCents !== null) {
        if (typeof costCents !== 'number' || !Number.isSafeInteger(costCents) || costCents < 0) fail();
        cost = costCents === 0 ? 0 : costCents;
        const nextSum = sum + cost;
        if (!Number.isSafeInteger(nextSum)) fail();
        sum = nextSum;
      } else {
        missing += 1;
      }

      const cleanAdvName = advertiserName.trim();
      const cleanCustName = customerName.trim();

      const prevCustName = dayCompanies.get(companyId);
      if (prevCustName !== undefined && prevCustName !== cleanCustName) ambiguous.add(companyId);
      counts.set(companyId, (counts.get(companyId) || 0)+1);
      dayCompanies.set(companyId, cleanCustName);

      if (mismatch) mismatches += 1;
      if (cleanCustName === '') unmapped += 1;

      records.set(advertiserId, {
        name: cleanAdvName,
        companyId,
        customerName: cleanCustName,
        cost,
        mismatch,
      });
    }

    snapshotSum += sum;
    if (!Number.isSafeInteger(snapshotSum)) fail();
    // Keep ambiguous source amounts only in the agency total and review list.
    if (ambiguous.size) {
      for (const rec of records.values()) {
        if (ambiguous.has(rec.companyId) && !rec.mismatch) {
          rec.mismatch = true;
          mismatches++;
        }
      }
    }
    nextDayIndex.set(day, {
      counts,
      records,
      overview: missing === 0 ? sum : null,
      accounts: rows.length,
      missing,
      mismatches,
      unmapped,
    });

    if (!firstDay || day < firstDay) firstDay = day;
    if (!lastDay || day > lastDay) lastDay = day;
  }

  // Preserve the last known owner, even if an account disappears from the
  // feed before both trial periods. Later accounts never affect past trials.
  // Aggregate the reported roster for display only. Trials still use readPeriod.
  const owners = new Map();
  const seen = new Set();
  const knownCounts = new Map();
  for (const date of [...nextDayIndex.keys()].sort()) {
    const entry = nextDayIndex.get(date);
    const companyCosts = new Map();
    const pendingCompanies = new Set();
    const pending = [];
    const activeCompanies = new Set();
    let activeAccounts = 0, knownSpend = 0, unverified = 0;
    for (const [id, {companyId, cost, customerName, mismatch}] of entry.records) {
      seen.add(id);
      if (cost !== null) knownSpend += cost;
      if (cost > 0) {
        activeAccounts++;
        if (customerName && !mismatch) activeCompanies.add(companyId);
        else unverified++;
      }
      const prior = owners.get(id);
      if (mismatch || !customerName) {
        // Unconfirmed transfers must neither close the previous assignment nor
        // establish a new one. Both candidate totals are incomplete for this day.
        pendingCompanies.add(companyId);
        if (prior) pendingCompanies.add(prior);
        pending.push({id, name:entry.records.get(id).name || id, cost});
        continue;
      }
      if (cost === null) {
        companyCosts.set(companyId, null);
      } else {
        const prev = companyCosts.get(companyId);
        if (prev !== null) companyCosts.set(companyId, (prev || 0) + cost);
      }
      if (prior === companyId) continue;
      if (prior) knownCounts.set(prior, knownCounts.get(prior) - 1);
      owners.set(id, companyId);
      knownCounts.set(companyId, (knownCounts.get(companyId) || 0) + 1);
    }
    entry.knownCounts = new Map(knownCounts);
    entry.pendingCompanies = pendingCompanies;
    entry.pending = pending;
    // Keep the source total, current roster and confirmed spending clients
    // distinct. A former account can be absent due to closure or a missing row.
    entry.summary = {
      reportedCompanies:entry.counts.size,
      activeCompanies:activeCompanies.size,
      activeAccounts, unverified,
      knownSpend:entry.missing===entry.accounts ? null : knownSpend,
      absent:seen.size-entry.accounts,
    };
    for (const [companyId, total] of companyCosts) {
      if (total !== null && (knownCounts.get(companyId) || 0) > (entry.counts.get(companyId) || 0)) {
        companyCosts.set(companyId, null);
      }
    }
    entry.companyCosts = companyCosts;
  }

  exportWindows = new Map()
  for(const [d,range] of Object.entries(payload.capture_windows||{})){
    if(!nextDayIndex.has(d)||!Array.isArray(range)||range.length!==2)continue
    if(!range.every(t=>typeof t==='string'&&/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+08:00$/.test(t)&&Number.isFinite(Date.parse(t))))continue
    const [a,b]=range
    if(a>b||a.slice(0,10)!==b.slice(0,10)||a.slice(0,10)<d)continue
    exportWindows.set(d,a.startsWith(d)?a.slice(11,16)+'–'+b.slice(11,16)+' 快照 · 非全天':'已结束日期 · '+b.slice(5,10)+' '+b.slice(11,16)+' 导出')
  }
  dayIndex = nextDayIndex;
  selectedDay = null;
  selectedRecords = null;
  FIRST_DAY = firstDay || fallbackDay;
  LAST_DAY = lastDay || fallbackDay;
  selectAdsDay(background && previousDay ? previousDay : LAST_DAY);
}

const customerLabel = rec => rec.customerName || `未命名客户 · ${rec.companyId}`;

// The assistant can inspect another date without changing the page's trial scope.
export function accountsOn(day) {
  const records = dayIndex.get(day)?.records;
  if (!records) return [];
  return Array.from(records).filter(([,rec])=>verified(rec)).map(([id, rec]) => ({
    id, name: rec.name || id, cost: rec.cost,
    client: {id: rec.companyId, name: customerLabel(rec)},
  }));
}

// Suggest a date only. Never apply an old owner to a different reporting day.
export function nearestAssignment(day, client, account = '') {
  const anchor = timestamp(day);
  if (!Number.isFinite(anchor) || (!client && !account)) return null;
  let best = null;
  let distance = Infinity;
  for (const [date, entry] of dayIndex) {
    const delta = Math.abs(timestamp(date) - anchor);
    if (delta > distance || (delta === distance && best && date < best.day)) continue;
    if (client && !entry.counts.has(client)) continue;
    const rec = account ? entry.records.get(account) :
      Array.from(entry.records.values()).find(row => row.companyId === client && verified(row));
    if (!verified(rec) || (client && rec.companyId !== client)) continue;
    best = {day:date, client:rec.companyId, name:customerLabel(rec), account};
    distance = delta;
  }
  return best;
}

export function selectAdsDay(day) {
  const targetDay = typeof day === 'string' ? day : '';
  if (targetDay === selectedDay) return;

  selectedDay = targetDay;
  const entry = dayIndex.get(targetDay);
  if (!entry) {
    selectedRecords = null;
    clients = [];
    accountList = [];
    allIds = [];
    return;
  }

  selectedRecords = entry.records;
  const clientMap = new Map();
  const nextClients = [];

  for (const [id, rec] of entry.records) {
    if (!verified(rec)) continue;
    let client = clientMap.get(rec.companyId);
    if (!client) {
      client = {
        id: rec.companyId,
        name: customerLabel(rec),
        industry: '巨量千川',
        accounts: [],
      };
      clientMap.set(rec.companyId, client);
      nextClients.push(client);
    }
    client.accounts.push({
      id,
      name: rec.name || id,
      mismatch: rec.mismatch,
    });
  }

  clients = nextClients;
  accountList = clients.flatMap(client => client.accounts.map(account => ({...account, client})));
  allIds = [...entry.records.keys()];
}

// Unassigned amounts remain visible once in the agency source, never under
// either candidate customer. Customer views only receive the pending status.
export function pendingAccounts(day) {
  return dayIndex.get(day)?.pending ?? [];
}

export function ownershipPending(day, companyId, id='') {
  const entry = dayIndex.get(day);
  if (!id) return !!entry?.pendingCompanies.has(companyId);
  const rec = entry?.records.get(id);
  return !!rec && !verified(rec);
}

export function companyCost(companyId, day) {
  if (typeof companyId !== 'string') return null;
  const entry = dayIndex.get(day);
  if (!entry || entry.pendingCompanies.has(companyId)) return null;
  return entry.companyCosts.get(companyId) ?? null;
}

// Include a column for every account reported for this company in the range.
// Never copy costs (or names) from days owned by a different company.
export function companyAccounts(companyId, days) {
  const accounts = new Map();
  for (const day of days) {
    const entry = dayIndex.get(day);
    if (!entry) continue;
    for (const [id, rec] of entry.records) {
      if (rec.companyId !== companyId || !verified(rec)) continue;
      let account = accounts.get(id);
      if (!account) {
        account = {id, byDay: new Map()};
        accounts.set(id, account);
      }
      account.name = rec.name || id;
      account.byDay.set(day, rec.cost);
    }
  }
  return [...accounts.values()];
}

export function overviewCost(day) {
  const entry = dayIndex.get(day);
  return entry ? entry.overview : null;
}

// The raw agency total is valid even when an owner is missing, but a change
// percentage is meaningful only for the same verified account/company pairs.
export function comparableOverview(day, priorDay) {
  const current=dayIndex.get(day), prior=dayIndex.get(priorDay);
  if (!current || !prior || current.overview==null || current.accounts!==prior.accounts ||
      current.pending.length || prior.pending.length) return null;
  for (const [id, rec] of current.records) {
    if (prior.records.get(id)?.companyId!==rec.companyId) return null;
  }
  return prior.overview;
}

export function coverage(day) {
  const entry = dayIndex.get(day);
  if (!entry) return { accounts: 0, missing: 0, mismatches: 0, unmapped: 0,
    reportedCompanies:0, activeCompanies:0, activeAccounts:0, unverified:0, knownSpend:null, absent:0 };
  return {
    ...entry.summary,
    accounts: entry.accounts,
    missing: entry.missing,
    mismatches: entry.mismatches,
    unmapped: entry.unmapped,
  };
}

// A fixed comparison keeps its original owner even after navigating to another
// day. Never substitute the account's owner on the newly selected date.
export function ownedSpend(id, day, companyId) {
  const rec = dayIndex.get(day)?.records.get(id);
  return verified(rec) && rec.companyId === companyId ? rec.cost : null;
}

export function spend(id, day) {
  const selected = selectedRecords?.get(id);
  return verified(selected) ? ownedSpend(id, day, selected.companyId) : null;
}

export function rebateSpend(id, day) {
  if (!selectedRecords) return null;
  const selRec = selectedRecords.get(id);
  if (!selRec || selRec.mismatch || selRec.customerName === '') return null;
  const entry = dayIndex.get(day);
  if (!entry) return null;
  const dayRec = entry.records.get(id);
  if (
    !dayRec ||
    dayRec.cost === null ||
    dayRec.mismatch ||
    dayRec.companyId !== selRec.companyId ||
    dayRec.customerName !== selRec.customerName
  ) {
    return null;
  }
  return dayRec.cost;
}

const accountCount = (day,owner) => dayIndex.get(day)?.counts.get(owner) || 0

// A change of ownership or an unverified row can still be viewed in daily
// reports. Never include it in a trial across the affected dates.
function readPeriod(ids, companyId, from, through) {
  const days = (timestamp(through)-timestamp(from))/millis+1
  const missing = reason => ({days, total:null, reason})
  if (!Number.isInteger(days) || days<1 || days>366) return missing('请选择有效的核算日期。')
  if (!ids.length || from<FIRST_DAY || through>LAST_DAY) return missing('当前周期缺少日报，未按零消耗处理。')
  let total = 0
  for (let i=0; i<days; i++) {
    const date = shift(from,i)
    if (companyId && ownershipPending(date,companyId)) {
      return missing(date+' 的客户归属待核，请核对日报。')
    }
    if (companyId && accountCount(date, companyId)!==ids.length) {
      return missing(date+' 的客户账户范围发生变化或缺报，请按账户核对。')
    }
    for (const id of ids) {
      const value = rebateSpend(id,date)
      if (value==null) return missing(date+' 的账户消耗缺报或归属不一致，请核对日报。')
      total += value
      if (!Number.isSafeInteger(total)) return missing('金额超出可精确核算范围。')
    }
  }
  return {days, total}
}

export function calc(accountIds, start, end, refStart, refEnd, deductionPct=null) {
  const ids = [...new Set(Array.isArray(accountIds)?accountIds:[accountIds])]
  const fail = missingReason => ({
    ...calculatePeriods(null,null,0,0,deductionPct), missingReason
  })
  if (refEnd>=start) return fail('参照期必须早于激励期。')
  if (start<'2026-01-01' || end>'2026-12-31') return fail('本算法仅适用于 2026 年内的激励期。')
  const owner=accountIds?.companyId
  const owners = new Set(ids.map(id=>selectedRecords?.get(id)?.companyId))
  if (owners.size>1 || (owner && !owners.has(owner))) return fail('请按同一客户的账户分别核算。')
  const current=readPeriod(ids,owner,start,end)
  const prior=readPeriod(ids,owner,refStart,refEnd)
  if (owner && current.total!=null && dayIndex.get(end)?.knownCounts.get(owner)>ids.length) {
    current.total=null
    current.reason='有历史账户在所选周期内缺报或消失，请按账户核对。'
  }
  const result=calculatePeriods(current.total,prior.total,current.days,prior.days,deductionPct)
  if(result.missing) result.missingReason=current.reason || prior.reason
  return result
}

// Whole-customer operating estimate: use each day's verified roster instead
// of backdating the cutoff-day roster. Keep the strict fixed-cohort path in calc.
export function calculateDailyOwnership(companyId, start, end, refStart, refEnd, pct) {
  const atCutoff = dayIndex.get(end);
  const name = [...(atCutoff?.records.values() || [])].find(r => r.companyId === companyId && !r.mismatch)?.customerName;
  const read = (from, through) => {
    const days = (timestamp(through) - timestamp(from)) / millis + 1;
    const incomplete = day => ({days, total:null, reason:day+' 客户日报缺报或归属待核。'});
    if (!name || !Number.isInteger(days) || days < 1 || days > 366) return incomplete(from);
    let total = 0;
    for (let i=0; i<days; i++) {
      const day = shift(from,i), entry = dayIndex.get(day);
      const amount = companyCost(companyId,day);
      if (amount == null) return incomplete(day); // Includes known accounts absent from the daily report.
      for (const r of entry.records.values()) {
        if (r.companyId === companyId && (r.mismatch || r.customerName !== name)) return incomplete(day);
      }
      total += amount;
      if (!Number.isSafeInteger(total)) return incomplete(day);
    }
    return {days,total};
  };
  const current = read(start,end), prior = read(refStart,refEnd);
  const result = calculatePeriods(current.total,prior.total,current.days,prior.days,pct);
  return {...result, dailyOwnership:true, ...(result.missing && {missingReason:current.reason || prior.reason})};
}
