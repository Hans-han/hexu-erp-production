// Reads are opt-in. Collection jobs, submissions and exports stay outside this cycle.
export const MINUTE = 60000
let writing = 0, version = 0
let verify = async () => true
export function setReadGuard(check) { verify = check }

export function beginWrite() {
  writing++
  version++
  return () => { writing-- }
}

const failed = new Set(), listeners = new Set()
export const hasStaleReads = () => failed.size > 0
export function subscribeStale(listener) {
  listeners.add(listener)
  return () => listeners.delete(listener)
}
export function markStale(key, stale) {
  const previous = hasStaleReads()
  if (stale) failed.add(key)
  else failed.delete(key)
  if (previous !== hasStaleReads()) listeners.forEach(fn => fn())
}

// One request at a time. A tab returning after several missed ticks only reads once.
export function scheduleRead(read, {interval=MINUTE, since=Date.now(), paused=()=>false}={}) {
  const period = Number.isFinite(interval) ? Math.max(5000,interval) : MINUTE
  let due = since + period, timer, pending, disposed = false, failures = 0
  const blocked = () => document.hidden || navigator.onLine === false || writing > 0 ||
    document.activeElement?.matches('input:not([type=search]):not([type=checkbox]):not([type=radio]),textarea,select,[contenteditable=true]') || paused()
  function schedule() {
    clearTimeout(timer)
    if (disposed || pending || document.hidden || navigator.onLine === false) return
    const left = due - Date.now()
    if (left > 0 || blocked()) {
      timer = setTimeout(schedule, left > 0 ? left : 3000)
      return
    }
    const epoch = version
    const controller = new AbortController()
    pending = controller
    const current = () => !disposed && epoch === version && !blocked()
    async function run() {
      try {
        if (await verify() && current()) {
          await read(controller.signal,current)
          failures = 0
        } else {
          failures++
        }
      } catch {
        failures++
      } finally {
        if (failures) due = Date.now() + Math.min(period, 1000 * 2 ** Math.min(failures,6))
        else if (current()) due = Date.now() + period
        pending = null
        if (!disposed) timer = setTimeout(schedule, Math.max(1000,due-Date.now()))
      }
    }
    void run()
  }
  const events = [[document,'visibilitychange'],[window,'online'],[window,'focus'],[document,'focusout']]
  events.forEach(([target,event])=>target.addEventListener(event,schedule))
  schedule()
  return () => {
    disposed = true
    clearTimeout(timer)
    pending?.abort()
    events.forEach(([target,event])=>target.removeEventListener(event,schedule))
  }
}
