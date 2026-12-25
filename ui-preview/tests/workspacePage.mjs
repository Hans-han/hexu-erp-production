// Formal app pages live in main. Detail editors and the finder remain dialogs.
export function workspacePage(page,title){
  const section=page.locator('main section[data-workspace-page]')
  return title?section.filter({has:page.getByRole('heading',{name:title,level:1,exact:true})}):section
}

export async function openWorkspaceDesk(page,label){
  await page.getByRole('button',{name:'全局搜索',exact:true}).click()
  const picker=page.getByRole('dialog',{name:'全局搜索',exact:true})
  await picker.getByRole('searchbox',{name:'全局搜索'}).fill(label)
  await picker.locator('.option .name').and(picker.getByText(label,{exact:true})).click()
  await picker.waitFor({state:'hidden'})
  await workspacePage(page).locator('.workspace-head h1').waitFor()
}

export async function tradeView(page,label){
  await page.getByRole('button',{name:'分销',exact:true}).click()
  const tabs=page.getByRole('main').getByRole('navigation',{name:'分销视图'})
  await tabs.getByRole('button',{name:label,exact:true}).click()
}
