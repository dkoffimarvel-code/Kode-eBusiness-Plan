// Saisie dans la grille : repère les cellules modifiées et prévient avant de quitter
(function(){
  const form=document.getElementById('sheet-form'); if(!form) return;
  let dirty=0;
  form.querySelectorAll('td.inp input').forEach(inp=>{
    inp.dataset.orig=inp.value;
    inp.addEventListener('input',()=>{
      const td=inp.closest('td'); const was=td.classList.contains('dirty');
      const now=inp.value!==inp.dataset.orig; td.classList.toggle('dirty',now);
      dirty+= (now&&!was)?1:(!now&&was)?-1:0;
      document.getElementById('dirty-count').textContent=dirty?dirty+' modification(s) non enregistrée(s)':'';
    });
    inp.addEventListener('keydown',e=>{
      if(e.key==='Enter'){e.preventDefault();
        const all=[...form.querySelectorAll('td.inp input')]; const i=all.indexOf(inp);
        if(all[i+1]) all[i+1].focus();}
    });
  });
  form.addEventListener('submit',()=>{ dirty=0;
    // n'envoie que les cellules modifiées
    form.querySelectorAll('td.inp input').forEach(inp=>{ if(inp.value===inp.dataset.orig) inp.disabled=true; });
  });
  window.addEventListener('beforeunload',e=>{ if(dirty>0){e.preventDefault(); e.returnValue='';} });
})();
