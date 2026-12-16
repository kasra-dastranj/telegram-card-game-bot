/* Shared arena-effect editor. IDs come from authenticated catalog options. */
export function createEffectEditor({node,stats,state,$}) {
function choiceGroup(title, className, options, selected=[]) {
  const box=node('div','choice-group '+className), heading=node('strong','',title);
  const search=node('input','input'),list=node('div','choice-list');
  search.type='search';search.placeholder='جست‌وجو…';search.ariaLabel='جست‌وجو در '+title;
  const known=new Map(options.map(item=>[item.id,item.name]));
  for(const id of selected)if(!known.has(id))known.set(id,'انتخاب قبلی: '+id);
  for(const [id,name] of known){
    const label=node('label','switch'),input=node('input');
    input.type='checkbox';input.value=id;input.checked=selected.includes(id);
    label.append(input,document.createTextNode(name));list.append(label);
  }
  search.oninput=()=>{const text=search.value.trim().toLocaleLowerCase();for(const label of list.children)label.hidden=!label.textContent.toLocaleLowerCase().includes(text);};
  box.append(heading,search,list);return box;
}
function selectedChoices(row,className){return [...row.querySelectorAll('.'+className+' input[type=checkbox]:checked')].map(input=>input.value);}
function effectRow(value={condition:{card_type:'power'},target_stat:'power',delta:1},container='effects'){
  const row=node('fieldset','effect-row'),grid=node('div','grid');
  const c=value.condition||{card_type:value.card_type||'power'};
  function field(title,element){const label=node('label','field');label.append(document.createTextNode(title),element);return label;}
  const selector=node('select','input selector'),type=node('select','input type'),stat=node('select','input stat'),delta=node('input','input delta');
  for(const [key,title] of [['type','نوع کارت'],['collection','یک یا چند مجموعه'],['cards','شخصیت‌های مشخص'],['all','همهٔ کارت‌ها']])selector.append(new Option(title,key));
  const statNames={power:'قدرت',speed:'سرعت',iq:'هوش',popularity:'محبوبیت'};
  const typeNames={power:'قدرتی',speed:'سرعتی',iq:'هوشی',popularity:'محبوبیتی'};
  for(const key of stats){type.append(new Option(typeNames[key],key));stat.append(new Option(statNames[key],key));}
  selector.value=c.selector||'type';type.value=c.card_type||'power';stat.value=value.target_stat||value.stat||'power';
  delta.type='number';delta.dir='ltr';delta.min='-10';delta.max='10';delta.step='1';delta.value=value.delta??1;
  selector.ariaLabel='هدف قانون';type.ariaLabel='نوع کارت Effect';stat.ariaLabel='ویژگی هدف Effect';delta.ariaLabel='مقدار Effect';
  const typeField=field('نوع کارت',type);
  grid.append(field('این قانون روی چه کارت‌هایی اثر دارد؟',selector),typeField,field('ویژگی',stat),field('تغییر عددی (مثبت یا منفی)',delta));row.append(grid);
  const cards=choiceGroup('انتخاب شخصیت‌ها','card-choices',state.cardOptions,c.card_ids||[]);
  const collections=choiceGroup('انتخاب مجموعه‌ها؛ عضویت در یکی کافی است','collection-choices',state.collectionOptions.map(name=>({id:name,name})),c.collections||[]);
  row.append(cards,collections);
  const advanced=node('details'),summary=node('summary','','استثناها و فرم‌های کارت (اختیاری)');
  advanced.append(summary,choiceGroup('این شخصیت‌ها مستثنا باشند','exclude-choices',state.cardOptions,c.exclude_card_ids||[]),
    choiceGroup('فرم‌ها؛ بدون انتخاب یعنی همهٔ فرم‌ها','rarity-choices',['normal','epic','legend','rare'].map(id=>({id,name:id.toUpperCase()})),c.rarities||[]));
  if(c.exclude_card_ids?.length||c.rarities?.length)advanced.open=true;
  const remove=node('button','btn danger','حذف قانون');remove.type='button';remove.ariaLabel='حذف Effect';remove.onclick=()=>{row.remove();state.dirty=true;};
  function visibility(){typeField.hidden=selector.value!=='type';cards.hidden=selector.value!=='cards';collections.hidden=selector.value!=='collection';}
  selector.onchange=visibility;visibility();row.append(advanced,remove);$(container).append(row);
}
function effectPayload(container){
  return [...$(container).querySelectorAll('.effect-row')].map((row,priority)=>{
    const selector=row.querySelector('.selector').value;
    let condition=selector==='type'?{card_type:row.querySelector('.type').value}:{selector};
    if(selector==='cards')condition.card_ids=selectedChoices(row,'card-choices');
    if(selector==='collection')condition.collections=selectedChoices(row,'collection-choices');
    for(const [key,className] of [['exclude_card_ids','exclude-choices'],['rarities','rarity-choices']]){
      const values=selectedChoices(row,className);if(values.length)condition[key]=values;
    }
    return {type:'stat_modifier',condition,target_stat:row.querySelector('.stat').value,delta:Number(row.querySelector('.delta').value),priority};
  });
}
return {effectRow,effectPayload};
}
