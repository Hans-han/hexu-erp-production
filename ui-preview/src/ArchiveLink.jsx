import React,{useContext} from 'react'
import {ArchiveContext} from './localArchiveApi.js'
import {Button} from './ui.jsx'
import {IconPaperclip} from '@tabler/icons-react'
export default function ArchiveLink({order,party,invoice,batch,kind,children='关联资料'}){
 const show=useContext(ArchiveContext)
 if(!show)return null
 return <Button kind="link" className="archive-link" onClick={()=>show({order,party,invoice,batch,kind})}>
    <IconPaperclip size={15}/>{children}
  </Button>
}
