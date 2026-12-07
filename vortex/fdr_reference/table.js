/* Small progressive enhancement: all data remains readable if JavaScript is off. */
const input=document.querySelector('#team-filter'), select=document.querySelector('#sort');
function update(){
  const search=(input?.value||'').toLowerCase(), key=select?.value||'fdr';
  document.querySelectorAll('[data-panel] tbody').forEach(body=>{
    const rows=[...body.rows];
    rows.sort((a,b)=>key==='name'?a.dataset.name.localeCompare(b.dataset.name):
      (key==='fdr'?1:-1)*(Number(a.dataset[key])-Number(b.dataset[key]))||a.dataset.name.localeCompare(b.dataset.name));
    rows.forEach(row=>{row.hidden=!row.dataset.name.toLowerCase().includes(search);body.append(row)});
  });
  const active=document.querySelector('[data-panel]:not([hidden]) tbody');
  document.querySelector('#empty-filter').hidden=!active||[...active.rows].some(row=>!row.hidden);
}
document.querySelectorAll('[data-mode]').forEach(button=>button.addEventListener('click',()=>{
  document.querySelectorAll('[data-panel]').forEach(panel=>panel.hidden=panel.dataset.panel!==button.dataset.mode);
  document.querySelectorAll('[data-mode]').forEach(other=>other.setAttribute('aria-pressed',String(other===button)));update();
}));
input?.addEventListener('input',update);select?.addEventListener('change',update);
const dialog=document.querySelector('#tooltip');
document.querySelectorAll('[data-tip]').forEach(cell=>{
  cell.title=cell.dataset.tip;
  cell.addEventListener('click',()=>{dialog.querySelector('p').textContent=cell.dataset.tip;dialog.showModal()});
});
document.querySelector('#close-tip')?.addEventListener('click',()=>dialog.close());
