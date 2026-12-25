import {createContext} from 'react'
import {post} from './liveApi.js'

// This context deliberately survives a nested Drawer. Never pass a document
// or an order reference in the URL or in browser storage.
export const ArchiveContext=createContext(null)
export function localArchiveAvailable(session) {
 return ['private','trial'].includes(session?.localArchive)&&
    ['sample','reports','acceptance'].includes(session.localContext)&&(session.role==='admin'||(session.role==='sales'&&session.localContext==='acceptance'&&session.modules?.includes('materials')))&&
    typeof location!=='undefined'&&location.hostname==='127.0.0.1'
}
export function archiveRequest(payload){
 if(typeof location==='undefined'||location.hostname!=='127.0.0.1')throw Error('资料只在本机打开。')
 return post('/api/local-archive',payload)
}
