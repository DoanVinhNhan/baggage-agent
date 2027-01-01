"""Build a self-contained Vietnamese review page, entirely offline."""

import csv
from base import ART, OUT, read, dump

html = """<!doctype html><html lang="vi"><meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Tra cứu ontology hành lý</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f5ef;color:#162f33;font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}header{background:#10363b;color:white;padding:32px 5vw 0}main{padding:22px 5vw 55px;max-width:1900px;margin:auto}h1{margin:8px 0;font-size:clamp(26px,4vw,44px);letter-spacing:-.04em;line-height:1.15}header p{color:#cae4df;margin:10px 0 24px}.mark{font-size:12px;letter-spacing:.13em;font-weight:600;color:#a0ddce}nav{display:flex;gap:22px;flex-wrap:wrap}button,select,input{font:inherit;color:inherit;border:1px solid #ccd7d6;background:white;padding:10px 12px;border-radius:7px;min-width:0}button{cursor:pointer}nav button{border:0;padding:10px 0 13px;color:#d0dfdc;background:none;border-bottom:3px solid transparent;border-radius:0}nav .on{color:white;border-color:#f3be67}.filters{display:grid;grid-template-columns:2fr 1fr 1fr;gap:10px;align-items:stretch}input{width:100%}small,.dim{color:#546d6e}small{font-size:13px}#note{font-size:14px;margin:14px 0;color:#465f61}.list{border:1px solid #d5deda;background:white;border-radius:10px;overflow:hidden}details+details{border-top:1px solid #e4ebe7}summary{padding:16px;cursor:pointer;display:flex;gap:18px;justify-content:space-between;align-items:center}summary::-webkit-details-marker{display:none}summary:hover,details[open]>summary{background:#eef6f3}summary>span:last-child{font-size:13px;white-space:nowrap}summary strong:before{content:'＋';color:#197565;margin-right:12px}details[open]>summary strong:before{content:'−'}summary small{display:block;margin-left:28px}.terms{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(320px,100%),1fr));gap:10px;background:#f8fbfa;padding:12px}.card{font-size:14px;border:1px solid #d8e2df;border-radius:8px;padding:14px;background:white;overflow-wrap:anywhere}.card strong{font-size:16px}.badge{font-size:12px;background:#e4f2ec;color:#286152;border-radius:4px;display:inline-block;margin:6px 6px 3px 0;padding:2px 6px}.amber{background:#fcf0d9;color:#84591d}p{margin:5px 0 9px}code{font:12px/1.65 ui-monospace,monospace;overflow-wrap:anywhere;color:#506b6b}footer{margin-top:16px;color:#516668;font-size:13px}.row{padding:15px;border-bottom:1px solid #e2e9e7;overflow-wrap:anywhere}.row:last-child{border:0}a{color:#11615b}select{width:100%}.row strong{margin-right:12px}.legend{background:#fff7e9;color:#80551c;padding:13px 16px;border-left:3px solid #ce9742;margin-bottom:18px}.empty{padding:24px} @media(max-width:750px){.filters{grid-template-columns:1fr}nav{gap:14px;font-size:14px}summary{align-items:flex-start;gap:6px}summary small{margin-left:0}header{padding-top:22px}.terms{padding:8px}summary>span:last-child{white-space:normal;text-align:right;max-width:105px}}
</style>
<header><div class=mark>BAGGAGE AGENT &nbsp; / &nbsp; BẢN NHÁP 01</div><h1>Từ điển hành lý</h1>
<p id=subtitle></p><nav id=nav></nav></header><main>
<div class=legend>Các tên gọi và liên kết chỉ hỗ trợ tìm tài liệu. Khớp từ không xác nhận quy định vận chuyển hay phạm vi áp dụng.</div>
<div class=filters><input id=search placeholder="Tìm có dấu hoặc không dấu…" aria-label="Từ khóa"><select id=group aria-label="Nhóm"></select><select id=filter aria-label="Bộ lọc"></select></div>
<div id=note></div><div id=content class=list></div>
<footer>Đối chiếu tên với <a href="https://support.google.com/merchants/answer/6324436">Google Product Taxonomy</a>, <a href="https://world.openfoodfacts.org/data/taxonomies/categories.json">Open Food Facts</a> và <a href="https://www.faa.gov/hazmat/packsafe/printable-chart">FAA PackSafe</a>. Các mã nguồn trỏ đến vị trí kiểm tra lại trong kho.</footer></main>
<script type=application/json id=data>__DATA__</script>
<script>
const {tree:t,ev,documents,stats}=JSON.parse(document.getElementById('data').textContent),$=id=>document.getElementById(id);
const all=[...t.nodes,...t.facets,...t.concepts], by=Object.fromEntries(all.map(x=>[x.id,x])), name=k=>by[k]?.name_vi||k, word=s=>String(s||'').toLowerCase().normalize("NFD").replace(/[\\u0300-\\u036f]/g,"").replace(/đ/g,'d'), e=x=>String(x??'').replace(/[&<>"']/g,z=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[z]));
const fmt=n=>Number(n).toLocaleString('vi-VN'),tags={A:'Nghiệp vụ',V:'Vật phẩm',B:'Đánh giá',D:'Nguồn',F:'Đặc tính'},nbody=o=>o.mention_count>0,next=o=>o.catalog_refs?.length,link={may_have_feature:'Có thể có',has_feature:'Đặc tính',related_to:'Liên quan',used_for:'Dùng cho',used_with:'Dùng cùng',may_contain:'Có thể chứa'},links=k=>t.relations.filter(a=>a[0]===k).map(a=>link[a[1]]+' · '+name(a[2]));
const label=s=>'<span class=badge>'+e(s)+'</span>',warn=s=>'<span class="badge amber">'+e(s)+'</span>';
const fmtTerms=o=>[o.name_vi,o.name_en,o.id,...o.aliases,...o.mention_examples].join(' '),nV=t.concepts.filter(o=>o.id[0]==='V').length;
$('subtitle').textContent=fmt(nV)+' vật phẩm  ·  '+fmt(t.concepts.length-nV)+' tình huống  ·  '+stats.length+' nhánh cấp 3  ·  '+documents.length+' tài liệu';
let mode='V';
function select(mode2){mode=mode2;$('search').value='';$('nav').innerHTML=['V','A','F','D','B'].map(k=>'<button type=button class="'+(mode===k?'on':'')+'" data-mode="'+k+'">'+tags[k]+'</button>').join('');
for(const b of $('nav').children)b.onclick=()=>select(b.dataset.mode);
let groups=t.nodes.filter(n=>n.parent_id===mode).map(n=>[n.id,n.name_vi]);
let opts=[['','Tất cả tên gọi'],['body','Khớp nội dung'],['ext','Khớp danh mục ngoài'],['none','Chưa khớp tên'],['llm','Ứng viên LLM'],['gap','Nhánh chưa khớp nguyên văn']];
if(mode==='B'){groups=[['I','Independent'],['F','Flexibility']];opts=[['','Tất cả câu'],['miss','Thiếu khái niệm'],['ok','Đủ mục đã gán'],['na','Không có nhãn']]}
if(mode==='D'){groups=[...new Set(documents.map(r=>r.lang))].map(k=>[k,k.toUpperCase()]);opts=[['','Tất cả tài liệu'],['gap','Chưa khớp cấp 4']]}
if(mode==='F'){groups=[];opts=[['','Toàn bộ đặc tính']]}
for(const [id,pairs] of [['group',[['','Tất cả nhóm'],...groups]],['filter',opts]])$(id).innerHTML=pairs.map(([v,n])=>'<option value="'+e(v)+'">'+e(n)+'</option>').join('');
render()}
function card(o){const hints=links(o.id);return '<div class=card><strong>'+e(o.name_vi)+'</strong><br><small>'+e(o.name_en||'')+'</small><p>'+e(o.aliases.join(' · '))+'</p>'+(o.origin==='llm'?warn('LLM đề xuất'):label('Biên tập'))+(o.mention_count?label(o.mention_count+' đoạn khớp'):warn('Chưa khớp thân bài'))+(next(o)?label('Danh mục ngoài'):'')+'<p>'+hints.map(e).join('<br>')+'</p><code>'+e(o.id)+'<br>'+[...o.mention_examples,...(o.catalog_refs||[])].map(e).join('<br>')+'</code></div>'}
function render(){const g=$('group').value,f=$('filter').value,q=word($('search').value.trim()),match=x=>word(x).includes(q);let h='',n=0,note='';
if(mode==='B'){for(const r of ev){if(!r.case.startsWith(g)||!match(Object.values(r).join(' '))||(f==='miss'&&!r.missing)||(f==='ok'&&(r.missing||!+r.targets))||(f==='na'&&+r.targets))continue;n++;h+='<div class=row><strong>'+e(r.case)+'</strong>'+(r.missing?warn(r.found+'/'+r.targets):label(+r.targets?'Đủ mục đã gán':'Chưa rõ vật phẩm'))+'<p>'+e(r.question)+'</p><small>Đã khớp · '+e(r.hits||'—')+'</small>'+(r.missing?'<p>Thiếu · '+e(r.missing.split(' ').map(name).join(' · '))+'</p>':'')+'</div>'}note=n+' câu · Chấm khớp từ trên '+ev.reduce((s,r)=>s+Number(r.targets),0)+' mục được gán thủ công. Không đo chất lượng câu trả lời. Mỗi cụm chỉ được tính một lần.'}
else if(mode==='D'){for(const r of documents){if((g&&g!==r.lang)||!match(Object.values(r).join(' '))||(f==='gap'&&+r.l4))continue;n++;h+='<div class=row><strong>'+e(r.source)+'</strong>'+label(r.lang)+' '+r.matching_chunks+'/'+r.chunks+' đoạn có từ khớp · '+r.l4+' mục cấp 4 · '+r.sections+' đề mục<p><small>'+e(r.parents.split(',').map(name).join(' · '))+'</small></p></div>'}note=n+' tài liệu · Số đoạn khớp chỉ tính thân bài. Nhóm bên dưới gồm cả gợi ý trong tóm tắt và đề mục.'}
else if(mode==='F'){let r=t.facets.filter(x=>match(fmtTerms(x)));h='<div class=terms>'+r.map(card).join('')+'</div>';note=r.length+' đặc tính dùng chung'}
else{for(const r of stats){const p=by[r.id];if(p.id[0]!==mode||(g&&p.parent_id!==g)||(f==='gap'&&(+r.body_hit||+r.parent_hits)))continue;
const parentHit=match(r.group+' '+fmtTerms(p)),list=t.concepts.filter(x=>x.parent_id===p.id&&(parentHit||match(fmtTerms(x)))&&(!f||f==='gap'||f==='body'&&nbody(x)||f==='ext'&&next(x)||f==='llm'&&x.origin==='llm'||f==='none'&&!nbody(x)&&!next(x)));
if(!list.length)continue;n+=list.length;
h+='<details '+(q&&list.length<14?'open':'')+'><summary><span><strong>'+e(r.name)+'</strong><small>'+e(r.group)+' · '+e(r.id)+'</small></span><span>'+list.length+' mục<br><small>'+r.body_hit+'/'+r.terms+' khớp nội dung</small></span></summary><div class=row>'+[...p.aliases,...links(p.id)].map(label).join(' ')+' <small>'+p.mention_count+' đoạn khớp tên nhóm</small></div><div class=terms>'+list.map(card).join('')+'</div></details>'}
note=fmt(n)+' mục · Chọn nhánh để xem tên, từ đồng nghĩa, quan hệ và mã đoạn gốc.'}
$('note').textContent=note;$('content').innerHTML=h||'<div class=empty>Không có kết quả phù hợp.</div>'}
$('search').oninput=render;$('group').onchange=render;$('filter').onchange=render;select('V')
</script></html>"""


def table(name):
    with (OUT / "checks" / name).open(encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter="\t"))


def main():
    data = {
        "tree": read(ART / "ontology_v1.json"),
        "ev": table("evaluation.tsv"),
        "documents": table("documents.tsv"),
        "stats": table("branches.tsv"),
    }
    (OUT / "ontology-review.html").write_text(
        html.replace("__DATA__", dump(data).replace("<", "\\u003c")), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
