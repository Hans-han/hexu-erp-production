import React from 'react'
import {IconCheck, IconSortDescending} from '@tabler/icons-react'
import {Button} from './ui.jsx'

export default function AdPriorityButton({active, onChange, date}) {
  const Icon = active ? IconCheck : IconSortDescending
  return <Button kind={active ? 'primary' : 'plain'} aria-pressed={active}
    title={'同一账户的单户余额和 '+date+' 消耗均大于零时排在前面。组内按消耗从高到低排列。'+(active?'点击恢复原排序。':'')}
    onClick={()=>onChange(!active)}>
    <Icon size={16} aria-hidden="true"/>有余额且有消耗优先
  </Button>
}
