function enterpriseProductEntries(products, releases, signals, firmId) {
  const entries=products.map(product=>({...product,releases:[],signals:[],comments:[]}));
  const byApp=new Map(entries.filter(entry=>entry.app_id).map(entry=>['appstore:'+entry.app_id,entry]));
  const matchers=new Map();
  for (const entry of entries) {
    if (!entry.release_title) continue;
    const owner=firmId(entry.company);
    if (!matchers.has(owner)) matchers.set(owner,[]);
    matchers.get(owner).push([entry,new RegExp(entry.release_title,'iu')]);
  }
  const unlinked=[];
  for (const row of releases) {
    const owner=firmId(row.entity);
    const exact=byApp.get(postKey(row.source_url));
    const matches=exact && firmId(exact.company)===owner?[exact]:
      (matchers.get(owner) || []).filter(([,pattern])=>pattern.test(row.title)).map(([entry])=>entry);
    if (matches.length===1) matches[0].releases.push(row);
    else unlinked.push(row);
  }
  for (const row of signals) {
    const comment=row.record_type==='comment';
    if (comment?row.channel!=='App Store':row.channel!=='AppStore应用(实时API)') continue;
    const product=byApp.get(postKey(comment?row.parent_url:row.source_url));
    if (product) product[comment?'comments':'signals'].push(row);
  }
  return {entries,unlinked};
}

function renderEnterpriseProducts() {
  const panel=document.getElementById('tab-products');
  const linkKey=JSON.stringify(enterpriseScope);
  if (panel.childElementCount && panel.dataset.linkKey===linkKey) return;
  panel.dataset.linkKey=linkKey;
  const directory=enterpriseDirectory();
  const releases=(DATA.institutions?.research_directions || []).filter(row=>row.classification.category==='产品发布');
  const {entries,unlinked}=enterpriseProductEntries(directory.rules.products || [],releases,DATA.signals || [],directory.firmId);
  const firm=name=>directory.firms.get(directory.firmId(name));
  const companyNames=[...new Set([...entries.map(row=>row.company),...unlinked.map(row=>firm(row.entity)?.name || row.entity)])].sort((a,b)=>a.localeCompare(b,'zh-CN'));
  const group=enterpriseScope.partition && scopedEnterpriseFirms(directory,enterpriseScope);
  const firmChoices=group && new Set(group.map(f=>f.id));
  let partition=group?enterpriseScope.partition:'', company=enterpriseScope.company || '', form='', query='', selected='', initialScope=firmChoices;
  panel.innerHTML='<section class="inspector institution-page enterprise-page"><div class="inst-heading"><h2>产品与市场反响</h2><span class="product-count" aria-live="polite"></span></div>'+
    '<div class="institution-filters"><label>地域 <select data-product-field="partition"><option value="">全部</option><option value="domestic">国内</option><option value="international">国外</option></select></label>'+
    '<label>企业 <select data-product-field="company"></select></label><label>产品形态 <select data-product-field="form"></select></label>'+
    '<label>搜索 <input type="search" placeholder="企业或产品名称"></label></div><div class="enterprise-workspace product-workspace">'+
    '<section class="enterprise-card"><h3>产品</h3><p class="enterprise-note product-scope"></p><div class="enterprise-groups" aria-label="产品列表"></div></section>'+
    '<section class="enterprise-card product-detail"></section></div><details class="enterprise-card product-unlinked"><summary>待核对产品归属的发布公告</summary><div class="institution-results"></div></details></section>';
  const get=selector=>panel.querySelector(selector);
  const field=name=>get('[data-product-field="'+name+'"]');
  const sourceAnchor=(url,label)=>{
    const source=sourceLink(url);
    return source?'<a href="'+esc(source.url)+'" target="_blank" rel="noopener noreferrer">'+esc(label)+' ↗</a>':'';
  };
  const fits=name=>{
    const owner=firm(name);
    return (!partition || owner?.partition===partition) && (!initialScope || initialScope.has(owner?.id));
  };
  const record=(row,summary=true)=>'<li><span>'+esc(row.title)+'<small>'+esc([firm(row.entity)?.name || row.entity,institutionDate(row)].filter(Boolean).join(' · '))+
    '</small>'+(summary && row.summary?'<small>'+esc(row.summary)+'</small>':'')+'</span>'+sourceAnchor(row.source_url,'原文')+'</li>';

  function draw() {
    field('partition').value=partition;
    const companies=companyNames.filter(fits);
    field('company').replaceChildren(new Option('全部',''),...companies.map(name=>new Option(name,directory.firmId(name))));
    if (!companies.some(name=>directory.firmId(name)===company)) company='';
    field('company').value=company;
    const inCompany=name=>fits(name) && (!company || company===directory.firmId(name));
    const scoped=entries.filter(row=>inCompany(row.company));
    const forms=[...new Set(scoped.map(row=>row.form))].sort((a,b)=>a.localeCompare(b,'zh-CN'));
    if (!forms.includes(form)) form='';
    field('form').replaceChildren(new Option('全部',''),...forms.map(label=>new Option(label,label)));
    field('form').value=form;
    const match=text=>enterpriseNameKey(text).includes(query);
    const visible=scoped.filter(row=>(!form || row.form===form) && match(row.name+' '+row.company+' '+row.form));
    if (!visible.some(row=>row.id===selected)) selected=visible[0]?.id || '';
    get('.product-count').textContent=visible.length+' 项产品';
    get('.product-scope').textContent=initialScope?'已沿用发展方向的企业范围，可切换地域解除。':'';
    get('.enterprise-groups').innerHTML=visible.map(row=>'<button type="button" class="btn" data-product="'+esc(row.id)+
      '" aria-pressed="'+(selected===row.id)+'">'+esc(row.name)+'<small>'+esc(row.company+' · '+row.form)+'</small></button>').join('') || '<p>当前范围暂无关联产品。</p>';
    const product=visible.find(row=>row.id===selected);
    const outlet=get('.product-detail');
    if (!product) outlet.innerHTML='<p class="enterprise-note">切换筛选可查看其他产品。</p>';
    else {
      const releases=product.releases.slice().sort((a,b)=>institutionDate(b).localeCompare(institutionDate(a)));
      const comments=product.comments.slice().sort((a,b)=>(b.source_published_at || '').localeCompare(a.source_published_at || ''));
      const signal=product.signals[0];
      const signalButton=signal?'<button class="btn" type="button" data-product-evidence="'+esc(recordKey(signal))+'">查看信号 '+esc(recordIdLabel(signal))+'</button>':'';
      const reviewRow=row=>'<li><span>'+esc(signalExcerpt(row.content,135))+'<small>'+esc([
        signalPublishedText(row),row.metric_primary,row.app_version && '版本 '+row.app_version,
        row.published_time_source==='appstore_product_page_review_date' && '商店展示评价'].filter(Boolean).join(' · '))+
        '</small></span><button type="button" class="btn" data-product-evidence="'+esc(recordKey(row))+'">'+esc(recordIdLabel(row))+'</button></li>';
      outlet.innerHTML='<div class="enterprise-card-head"><h3>'+esc(product.name)+'</h3><span>'+esc(product.company+' · '+product.form)+'</span></div>'+
        '<section><div class="enterprise-card-head"><h4>产品发布</h4><span>'+releases.length+' 条</span></div>'+
        (releases.length?'<ul class="inst-compact-records">'+releases.map(row=>record(row)).join('')+'</ul>':'<p class="enterprise-note">暂无已关联的发布资料。</p>')+'</section>'+
        '<section><div class="enterprise-card-head"><h4>市场反响</h4>'+signalButton+'</div>'+
        (product.app_id?'<p class="enterprise-note">中国区 App Store，评价按应用 ID 关联。评价源为空时收录商店展示的评价。 '+
          sourceAnchor('https://apps.apple.com/cn/app/id'+product.app_id,'应用商店')+'</p>':'')+
        (comments.length?'<p class="enterprise-note">库内 '+comments.length+' 条评价，按来源日期从新到旧。</p><ul class="inst-compact-records product-reviews">'+
          comments.slice(0,12).map(reviewRow).join('')+'</ul>'+(comments.length>12?'<button type="button" class="btn product-review-more">显示更多</button>':''):
          '<p class="enterprise-note">'+(product.app_id && !DATA.comment_coverage?'可在本地完整看板查看已采样评价。':'暂无可关联的公开评价。')+'</p>')+'</section>';
      const more=outlet.querySelector('.product-review-more');
      if (more) {
        let shown=12;
        more.onclick=()=>{
          outlet.querySelector('.product-reviews').insertAdjacentHTML('beforeend',comments.slice(shown,shown+12).map(reviewRow).join(''));
          shown+=12;
          more.hidden=shown>=comments.length;
        };
      }
    }
    const remaining=unlinked.filter(row=>!form && inCompany(row.entity) && match(row.entity+' '+row.title))
      .sort((a,b)=>institutionDate(b).localeCompare(institutionDate(a)));
    const extra=get('.product-unlinked');
    extra.hidden=!remaining.length;
    extra.querySelector('summary').textContent='待核对产品归属的发布公告 · '+remaining.length+' 条';
    extra.querySelector('.institution-results').innerHTML='<ul class="inst-compact-records">'+remaining.map(row=>record(row,false)).join('')+'</ul>';
  }
  field('partition').onchange=event=>{partition=event.target.value; initialScope=null; company=''; draw();};
  field('company').onchange=event=>{company=event.target.value; draw();};
  field('form').onchange=event=>{form=event.target.value; draw();};
  get('input[type="search"]').oninput=event=>{query=enterpriseNameKey(event.target.value); draw();};
  panel.onclick=event=>{
    const evidence=event.target.closest('[data-product-evidence]');
    if (evidence) return openSnap(evidence.dataset.productEvidence);
    const product=event.target.closest('[data-product]');
    if (!product) return;
    selected=product.dataset.product;
    draw();
    get('[data-product="'+selected+'"]').focus({preventScroll:true});
  };
  draw();
}
