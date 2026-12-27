// Only the separate acceptance build opts in. Unbundled tools default to off.
export const receiptSamples = typeof __RECEIPT_SAMPLES__ !== 'undefined' && __RECEIPT_SAMPLES__ === true
