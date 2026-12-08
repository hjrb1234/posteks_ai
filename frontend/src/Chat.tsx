import { useEffect, useRef, useState } from 'react';
import { ArrowUp, ArrowUpRight, Check, ChevronDown, CircleHelp, Copy, FileText, Globe, Headphones, ImageOff, Loader2, PackageSearch, Search, Sparkles, ShieldCheck, LockKeyhole, X, ExternalLink, BookOpen, Wrench, Mic, Square, Paperclip, Send, UserRound, AlertCircle } from 'lucide-react';
import { api, EQUIPMENT, errorMessage, upload, bytes, modelUnavailable, responseMessage, attachmentProcessingLabel, videoProcessingHint } from './api';
import type { Health, Message, Source, ConversationState, Attachment } from './api';

function DocumentSourceDrawer({source,onClose}:{source:Source;onClose:()=>void}){
  const privateOriginal=source.original_private===true||source.file_available===false;
  const [canReadOriginal,setCanReadOriginal]=useState<boolean|null>(privateOriginal?null:true);
  const [page,setPage]=useState(source.page||1),[text,setText]=useState(''),[error,setError]=useState(''),[imageError,setImageError]=useState(false),[totalPages,setTotalPages]=useState(source.pages||0),[previewUrl,setPreviewUrl]=useState<string|null>(null),[loaded,setLoaded]=useState(false),[pageWarning,setPageWarning]=useState('');
  useEffect(()=>{let active=true;if(!privateOriginal){setCanReadOriginal(true);return;}setCanReadOriginal(null);api<any>('/auth/me').then(value=>{if(active)setCanReadOriginal(['admin','operator','engineer'].includes(value.user?.role));}).catch(()=>{if(active)setCanReadOriginal(false);});return()=>{active=false;};},[source.document_id,privateOriginal]);
  useEffect(()=>{let active=true;setText('');setError('');setImageError(false);setPreviewUrl(null);setLoaded(false);setPageWarning('');if(canReadOriginal!==true){if(canReadOriginal===false){setText(source.text||source.excerpt||'Фрагмент этого источника не сохранён. Задайте вопрос снова, чтобы получить актуальное основание ответа.');setLoaded(true);}return;}api<{text:string;total_pages:number;image_url?:string|null;layout?:{ocr_status?:string;ocr_error?:string}}>(`/documents/${source.document_id}/pages/${page}`).then(result=>{if(!active)return;setText(result.text);setTotalPages(result.total_pages||source.pages||0);setPreviewUrl(result.image_url||null);if(result.layout?.ocr_error)setPageWarning(result.layout.ocr_error);}).catch(err=>{if(active)setError(errorMessage(err));}).finally(()=>{if(active)setLoaded(true);});return()=>{active=false;};},[source.document_id,page,canReadOriginal,source.text,source.excerpt]);
  useEffect(()=>{const handler=(event:KeyboardEvent)=>{if(event.key==='Escape')onClose();};window.addEventListener('keydown',handler);return()=>window.removeEventListener('keydown',handler);},[onClose]);
  const excerptOnly=privateOriginal&&canReadOriginal===false;
  return <div className="drawer-backdrop" onMouseDown={onClose}><section className="source-drawer" role="dialog" aria-modal="true" aria-label="Источник ответа" onMouseDown={e=>e.stopPropagation()}><div className="drawer-heading"><div className="document-icon"><FileText size={20}/></div><div><span className="eyebrow">ИСТОЧНИК ОТВЕТА</span><h2>{source.title||source.filename||'Документ'}</h2></div><button className="icon-button" aria-label="Закрыть источник" onClick={onClose}><X size={20}/></button></div><div className="source-toolbar"><span className="badge orange">Страница {page}</span>{canReadOriginal===true&&<a className="button secondary small" href={`/api/documents/${source.document_id}/file#page=${page}`} target="_blank" rel="noreferrer">Открыть оригинал <ExternalLink size={14}/></a>}</div>{excerptOnly?<div className="notice-banner source-private-notice"><LockKeyhole size={16}/><span>Для ответа разрешён этот фрагмент. Оригинал документа доступен только сотрудникам.</span></div>:canReadOriginal===null?<div className="loading-state"><Loader2 size={18} className="spin"/> Проверяем доступ к оригиналу…</div>:<div className="source-preview">{previewUrl&&!imageError?<img src={previewUrl} alt={`Страница ${page} документа`} onError={()=>setImageError(true)}/>:<div className="empty-inline"><FileText size={32}/><p>Предпросмотр страницы недоступен.<br/>Откройте оригинал или прочитайте текст ниже.</p></div>}</div>}<div className="source-text"><h3>{excerptOnly?'Фрагмент, использованный в ответе':'Текст страницы'}</h3>{pageWarning&&<div className="notice-banner">{pageWarning}</div>}{error?<div className="error-banner">{error}</div>:<p>{text||(loaded?'Распознанного текста этой страницы пока нет. Посмотрите изображение или оригинал документа; сотрудник может повторить обработку после настройки OCR.':'Загрузка текста…')}</p>}</div>{canReadOriginal===true&&<div className="drawer-footer"><button className="button secondary" disabled={page<=1} onClick={()=>setPage(p=>p-1)}>Назад</button><span className="muted">Страница {page}{totalPages?` из ${totalPages}`:''}</span><button className="button secondary" disabled={!!totalPages&&page>=totalPages} onClick={()=>setPage(p=>p+1)}>Следующая</button></div>}</section></div>
}


function officialSourceUrl(value:Source['url']){
  if(!value)return null;
  try{
    const url=new URL(value);
    return url.protocol==='https:'&&!url.username&&!url.password?url:null;
  }catch{return null;}
}

function OfficialSourceDrawer({source,onClose}:{source:Source;onClose:()=>void}){
  const url=officialSourceUrl(source.url);
  useEffect(()=>{
    const close=(event:KeyboardEvent)=>{if(event.key==='Escape')onClose();};
    window.addEventListener('keydown',close);
    return()=>window.removeEventListener('keydown',close);
  },[onClose]);
  return <div className="drawer-backdrop" onMouseDown={onClose}>
    <section className="source-drawer" role="dialog" aria-modal="true" aria-label="Официальный источник" onMouseDown={event=>event.stopPropagation()}>
      <div className="drawer-heading">
        <span className="metric-icon"><Globe size={20}/></span>
        <div><span className="eyebrow">{url?.hostname||'ОФИЦИАЛЬНЫЙ ИСТОЧНИК'}</span><h2>{source.title||'Документация производителя'}</h2></div>
        <button className="icon-button" aria-label="Закрыть источник" onClick={onClose}><X size={20}/></button>
      </div>
      <div className="source-toolbar">
        {!!source.page&&<span className="badge orange">Страница {source.page}</span>}
        {url&&<a className="button secondary small" href={url.href} target="_blank" rel="noreferrer">Открыть на сайте производителя <ExternalLink size={14}/></a>}
      </div>
      <div className="source-text"><h3>Фрагмент источника</h3><p>{source.text||source.excerpt||'Фрагмент источника недоступен.'}</p></div>
    </section>
  </div>;
}

export function SourceDrawer({source,onClose}:{source:Source;onClose:()=>void}){
  if(source.source_type==='official_web')return <OfficialSourceDrawer source={source} onClose={onClose}/>;
  if(source.source_type==='equipment_registry'||source.equipment_id)return <EquipmentSourceDrawer source={source} onClose={onClose}/>;
  if(source.source_type==='verified_solution'||source.solution_id)return <SolutionSourceDrawer source={source} onClose={onClose}/>;
  return <DocumentSourceDrawer key={`${source.document_id}-${source.page}-${source.original_private}-${source.file_available}`} source={source} onClose={onClose}/>;
}
function EquipmentSourceDrawer({source,onClose}:{source:Source;onClose:()=>void}){
 const[record,setRecord]=useState<any>(null),[error,setError]=useState('');
 useEffect(()=>{api(`/equipment/${source.equipment_id}/evidence`).then(setRecord).catch(err=>setError(errorMessage(err)));},[source.equipment_id]);
 useEffect(()=>{const close=(event:KeyboardEvent)=>{if(event.key==='Escape')onClose();};window.addEventListener('keydown',close);return()=>window.removeEventListener('keydown',close);},[onClose]);
 return <div className="drawer-backdrop" onMouseDown={onClose}><section className="source-drawer" role="dialog" aria-modal="true" aria-label="Запись реестра оборудования" onMouseDown={event=>event.stopPropagation()}><div className="drawer-heading"><span className="metric-icon"><PackageSearch size={20}/></span><div><span className="eyebrow">ВНУТРЕННИЙ РЕЕСТР</span><h2>{record?.title||source.title||'Оборудование'}</h2></div><button className="icon-button" onClick={onClose} aria-label="Закрыть источник"><X size={20}/></button></div><div className="source-text">{error?<div className="error-banner">{error}</div>:record?<><p className="notice-banner">Запись доступна только сотрудникам. Наличие оборудования в реестре не подтверждает совместимость деталей или гарантию.</p><dl className="settings-status">{[['Серийный номер',record.serial_number],['Модель',record.model],['Клиент',record.customer],['Проект',record.project],['Отгрузка',record.shipped_at]].map(([name,value])=><div key={name}><dt>{name}</dt><dd>{value||'Не указано'}</dd></div>)}</dl><h3>Сведения записи</h3><p>{record.text||source.text}</p></>:<p>Загружаем запись реестра…</p>}</div></section></div>;
}
function SolutionSourceDrawer({source,onClose}:{source:Source;onClose:()=>void}){
 const [solution,setSolution]=useState<any>(null),[error,setError]=useState('');
 useEffect(()=>{api(`/knowledge/solutions/${source.solution_id}`).then(setSolution).catch(err=>setError(errorMessage(err)));},[source.solution_id]);
 useEffect(()=>{const handler=(event:KeyboardEvent)=>{if(event.key==='Escape')onClose();};window.addEventListener('keydown',handler);return()=>window.removeEventListener('keydown',handler);},[onClose]);
 return <div className="drawer-backdrop" onMouseDown={onClose}><section className="source-drawer" role="dialog" aria-modal="true" aria-label="Проверенное решение" onMouseDown={e=>e.stopPropagation()}><div className="drawer-heading"><span className="metric-icon green"><ShieldCheck size={20}/></span><div><span className="eyebrow">ПРОВЕРЕННОЕ РЕШЕНИЕ</span><h2>{solution?.title||source.title}</h2></div><button className="icon-button" onClick={onClose} aria-label="Закрыть решение"><X size={19}/></button></div><div className="source-text">{error?<div className="error-banner">{error}</div>:solution?<><span className="badge green"><ShieldCheck size={12}/> Подтверждено сотрудником</span>{solution.equipment_model&&<p className="solution-model">Оборудование: {solution.equipment_model}</p>}<h3>Симптомы</h3><p>{solution.symptoms||'Не указаны'}</p><h3 className="solution-section">Решение</h3><MessageContent content={solution.actions||source.text||''}/>{solution.limitations&&<><h3 className="solution-section">Ограничения применения</h3><p>{solution.limitations}</p></>}{solution.source&&<><h3 className="solution-section">Основание</h3><p>{solution.source}</p></>}</>:<div className="loading-state"><Loader2 className="spin" size={18}/> Загружаем решение</div>}</div></section></div>;
}

export function MessageContent({content}:{content:string}){
  return <div className="message-content">{content.split(/\n\n+/).filter(Boolean).map((paragraph,index)=>{
    const lines=paragraph.split('\n');
    if(lines.every(line=>/^\s*[-•*]\s/.test(line)))return <ul key={index}>{lines.map((line,i)=><li key={i}>{line.replace(/^\s*[-•*]\s/,'')}</li>)}</ul>;
    return <p key={index}>{paragraph.split(/(\*\*[^*]+\*\*)/).map((part,i)=>part.startsWith('**')?<strong key={i}>{part.slice(2,-2)}</strong>:part)}</p>;
  })}</div>
}
export function SourceCards({sources,onOpen}:{sources:Source[];onOpen:(source:Source)=>void}){
  return <div className="source-cards">{sources.map((source,index)=>{
    const official=source.source_type==='official_web';
    const registry=source.source_type==='equipment_registry'||source.equipment_id;
    const solution=source.source_type==='verified_solution'||source.solution_id;
    const Icon=official?Globe:registry?PackageSearch:solution?ShieldCheck:FileText;
    const label=official
      ?[officialSourceUrl(source.url)?.hostname||'Официальный источник',source.page&&`Страница ${source.page}`].filter(Boolean).join(' · ')
      :registry?'Реестр · только сотрудники':solution?'Проверенное решение':`Страница ${source.page||1}`;
    return <button key={`${source.document_id||source.solution_id||source.equipment_id||source.url}-${source.page}-${index}`} className="source-card" onClick={()=>onOpen(source)}>
      <Icon size={16}/>
      <span><strong>{source.title||source.filename||'Документация'}</strong><small>{label}{source.model?` · ${source.model}`:''}</small></span>
      <ArrowUpRight size={14}/>
    </button>;
  })}</div>;
}

const starters=[{Icon:Wrench,title:'Помочь с неисправностью',text:'Разберёмся, что случилось',prompt:'Помогите разобраться с неисправностью оборудования. Какие данные нужны для диагностики?'},{Icon:BookOpen,title:'Найти в инструкции',text:'Ответ со ссылкой на страницу',prompt:'Какие инструкции по оборудованию доступны? Помогите найти нужный раздел.'},{Icon:PackageSearch,title:'Подобрать запчасть',text:'По узлу или серийному номеру',prompt:'Нужна запасная часть. Какие сведения об оборудовании и узле необходимо указать?'},{Icon:Headphones,title:'Обратиться в сервис',text:'Подготовить данные для инженера',prompt:'Как подготовить обращение в сервис ПОСТЭКС? Какие сведения нужно собрать?'}];

const escalationStatuses:Record<string,string>={queued:'В очереди специалиста',in_progress:'Специалист работает над вопросом',waiting_client:'Нужны сведения от вас',waiting_approval:'Ожидает согласования',resolved:'Обращение закрыто',cancelled:'Запрос отменён'};

function isPhoto(file:Attachment){
  return file.kind==='image'||/^image\/(?:jpeg|png|webp)$/i.test(file.mime_type||'')
    ||(!file.kind&&/\.(?:jpe?g|png|webp)$/i.test(file.filename));
}

function attachmentUrl(file:Attachment){
  return file.download_url||file.url||`/api/attachments/${encodeURIComponent(file.id)}/file`;
}

function PhotoPreview({file}:{file:Attachment}){
  const [unavailable,setUnavailable]=useState(false);
  const url=attachmentUrl(file);
  // Only request previews through the API that checks attachment ownership.
  const previewUrl=/^\/api\/attachments\/[a-f0-9]{32}\/file$/.test(url)?url:null;
  return <a className="chat-photo" href={previewUrl||`/api/attachments/${encodeURIComponent(file.id)}/file`}
    target="_blank" rel="noreferrer" aria-label={`Скачать ${file.filename}`} title={file.filename}>
    {previewUrl&&!unavailable
      ?<img src={previewUrl} alt={file.filename} decoding="async" onError={()=>setUnavailable(true)}/>
      :<ImageOff size={20} aria-hidden="true"/>}
  </a>;
}

function MessagePhotos({files}:{files?:Attachment[]}){
  const photos=files?.filter(isPhoto);
  return photos?.length?<div className="chat-message-photos">
    {photos.map(file=><PhotoPreview key={file.id} file={file}/>)}
  </div>:null;
}

function MessageAttachments({files}:{files?:Attachment[]}){
  const documents=files?.filter(file=>!isPhoto(file));
  return documents?.length?<div className="chat-message-attachments">{documents.map(file=>{
    const label=attachmentProcessingLabel(file),hint=videoProcessingHint(file);
    return <a key={file.id} className="chat-file" href={attachmentUrl(file)} target="_blank" rel="noreferrer">
      <FileText size={18}/><span>{file.filename}<small>{bytes(file.size_bytes)}{label&&` · ${label}`}</small>{hint&&<small>{hint}</small>}</span><ExternalLink size={14}/>
    </a>;
  })}</div>:null;
}

function PendingAttachments({files,onRemove}:{files:Attachment[];onRemove:(id:Attachment['id'])=>void}){
  if(!files.length)return null;
  return <div className="pending-attachments composer-attachments">
    {files.map(file=>{
      const photo=isPhoto(file),label=attachmentProcessingLabel(file);
      return <div key={file.id} className={photo?'pending-photo':undefined}>
        {photo?<PhotoPreview file={file}/>:<><FileText size={16}/><span>{file.filename}{label&&<small> · {label}</small>}</span></>}
        <button type="button" className="icon-button" onClick={()=>onRemove(file.id)} aria-label={`Убрать ${file.filename} из сообщения`}>
          <X size={14}/>
        </button>
      </div>;
    })}
  </div>;
}
export default function Chat({conversationId,health,onNavigate,onConversationChanged}:{conversationId?:string;health:Health|null;onNavigate:(path:string)=>void;onConversationChanged:()=>void}){
 const[messages,setMessages]=useState<Message[]>([]),[input,setInput]=useState(''),[model,setModel]=useState(''),[busy,setBusy]=useState(false),[loading,setLoading]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState(''),[source,setSource]=useState<Source|null>(null),[copied,setCopied]=useState<string|number|null>(null),[state,setState]=useState<ConversationState|null>(null),[escalation,setEscalation]=useState<any>(null),[handoffOpen,setHandoffOpen]=useState(false),[handoffReason,setHandoffReason]=useState(''),[requestedAction,setRequestedAction]=useState('remote_consultation'),[handoffBusy,setHandoffBusy]=useState(false),[attachments,setAttachments]=useState<Attachment[]>([]),[uploading,setUploading]=useState(false),[recording,setRecording]=useState(false),[transcribing,setTranscribing]=useState(false);
 const bottomRef=useRef<HTMLDivElement>(null),inputRef=useRef<HTMLTextAreaElement>(null),fileRef=useRef<HTMLInputElement>(null),activeId=useRef(conversationId),pendingConversation=useRef(''),recorder=useRef<MediaRecorder|null>(null),stream=useRef<MediaStream|null>(null),recordingTimer=useRef<ReturnType<typeof setTimeout>|null>(null);
 async function reloadConversation(id:string){const result=await api<{messages:Message[];state?:ConversationState;escalation?:any}>(`/conversations/${id}`);if(activeId.current===id){setMessages(result.messages||[]);setState(result.state||null);setEscalation(result.escalation||null);}}
 useEffect(()=>{activeId.current=conversationId;if(pendingConversation.current===conversationId){pendingConversation.current='';return;}setMessages([]);setState(null);setEscalation(null);setError('');setInput('');setAttachments([]);if(conversationId){setLoading(true);reloadConversation(conversationId).catch(err=>setError(errorMessage(err))).finally(()=>setLoading(false));}},[conversationId]);
 useEffect(()=>{if(!conversationId||!state?.escalation_id||busy||loading)return;const timer=setInterval(()=>void reloadConversation(conversationId).catch(err=>setError(errorMessage(err))),8000);return()=>clearInterval(timer);},[conversationId,state?.escalation_id,busy,loading]);
 useEffect(()=>{bottomRef.current?.scrollIntoView({behavior:'smooth',block:'end'});},[messages,busy]);
 useEffect(()=>()=>{if(recordingTimer.current)clearTimeout(recordingTimer.current);if(recorder.current){recorder.current.onstop=null;if(recorder.current.state==='recording')recorder.current.stop();}stream.current?.getTracks().forEach(track=>track.stop());},[]);
 async function send(value=input){const message=value.trim()||(attachments.length?'Проверьте приложенные файлы.':'');if(!message||busy||uploading||recording)return;const previous=messages,currentFiles=attachments;setInput('');setAttachments([]);setError('');setNotice('');setBusy(true);setMessages([...previous,{id:`local-${Date.now()}`,role:'user',content:message,attachments:currentFiles}]);try{const result=await api<any>('/chat',{method:'POST',body:JSON.stringify({message,conversation_id:conversationId||undefined,model:model||undefined,attachment_ids:currentFiles.map(file=>String(file.id))})});setMessages(current=>[...current,responseMessage(result)]);setState(result.state||null);setEscalation(result.escalation||null);if(!conversationId&&result.conversation_id){pendingConversation.current=String(result.conversation_id);onNavigate(`/chat/${result.conversation_id}`);}onConversationChanged();}catch(err){setError(errorMessage(err));setInput(value);setAttachments(currentFiles);setMessages(previous);}finally{setBusy(false);inputRef.current?.focus();}}
 async function copy(message:Message){try{if(navigator.clipboard?.writeText)await navigator.clipboard.writeText(message.content);else{const area=document.createElement('textarea');area.value=message.content;area.style.position='fixed';area.style.opacity='0';document.body.appendChild(area);area.select();const success=document.execCommand('copy');area.remove();if(!success)throw new Error('clipboard');}setCopied(message.id);setTimeout(()=>setCopied(null),2200);}catch{setError('Браузер не разрешил копирование. Выделите текст ответа вручную.');}}
 async function handoff(){setHandoffBusy(true);setError('');try{let id=conversationId;if(!id){const question=handoffReason.trim()||'Мне нужна дистанционная консультация специалиста.';const result=await api<any>('/chat',{method:'POST',body:JSON.stringify({message:question,model:model||undefined})});id=String(result.conversation_id);setMessages([{id:`u-${Date.now()}`,role:'user',content:question},responseMessage(result)]);pendingConversation.current=id;activeId.current=id;onNavigate(`/chat/${id}`);}const result=await api<any>(`/conversations/${id}/escalate`,{method:'POST',body:JSON.stringify({reason:handoffReason.trim()||undefined,requested_action:requestedAction})});setEscalation(result);setState(old=>({...old,escalation_id:result.id,task_status:result.status}));setNotice(result.notice||'Запрос передан специалисту вместе с историей диалога. Дата и условия консультации требуют согласования.');setHandoffOpen(false);await reloadConversation(id!);onConversationChanged();}catch(err){setError(errorMessage(err));}finally{setHandoffBusy(false);}}
 async function addFiles(files:File[]){
  if(!files.length)return;
  if(attachments.length+files.length>4){setError('К одному сообщению можно приложить не больше четырёх файлов.');return;}
  setUploading(true);setError('');setNotice('');
  const added:Attachment[]=[];
  try{
    for(const file of files){
      const result=await upload<Attachment>('/attachments',[file],'file',conversationId?{conversation_id:conversationId}:{});
      added.push({...result,size_bytes:result.size_bytes||file.size});
    }
  }catch(err){setError(errorMessage(err));}
  finally{
    setAttachments(current=>[...current,...added]);
    setNotice(added.map(file=>videoProcessingHint(file)||file.warnings?.join(' ')).filter(Boolean).join(' '));
    setUploading(false);
    if(fileRef.current)fileRef.current.value='';
  }
 }
 async function toggleVoice(){if(recording){if(recordingTimer.current)clearTimeout(recordingTimer.current);recorder.current?.stop();setRecording(false);return;}setError('');if(!navigator.mediaDevices?.getUserMedia||!window.MediaRecorder){setError('Голосовой ввод недоступен в этом браузере. Используйте современный браузер на localhost или HTTPS.');return;}try{stream.current=await navigator.mediaDevices.getUserMedia({audio:true});const parts:BlobPart[]=[];const current=new MediaRecorder(stream.current);recorder.current=current;current.ondataavailable=event=>{if(event.data.size)parts.push(event.data);};current.onstop=async()=>{if(recordingTimer.current)clearTimeout(recordingTimer.current);stream.current?.getTracks().forEach(track=>track.stop());setRecording(false);setTranscribing(true);try{const type=current.mimeType||'audio/webm';const file=new File([new Blob(parts,{type})],type.includes('mp4')?'voice.m4a':'voice.webm',{type});const result=await upload<{text:string;warnings?:string[]}>('/audio/transcribe',[file],'file');setInput(value=>[value,result.text].filter(Boolean).join('\n'));setNotice(['Речь распознана. Проверьте текст перед отправкой.',...(result.warnings||[])].join(' '));inputRef.current?.focus();}catch(err){setError(errorMessage(err));}finally{setTranscribing(false);}};current.start();setRecording(true);recordingTimer.current=setTimeout(()=>{if(current.state==='recording'){current.stop();setNotice('Запись остановлена: не более двух минут на одно сообщение.');}},120000);}catch{setError('Нет доступа к микрофону. Разрешите его в настройках браузера или напишите вопрос.');}}
 const empty=!messages.length&&!loading,escalationId=escalation?.id||state?.escalation_id,escalationStatus=escalation?.status||state?.task_status||'queued';
 return <div className="chat-page"><header className="chat-header"><div className="chat-title">Сервисный помощник <span className="badge subtle">AI</span></div><div className="chat-header-actions"><button className="button secondary small" onClick={()=>setHandoffOpen(true)} disabled={busy||handoffBusy}><Headphones size={16}/><span>Позвать специалиста</span></button><div className="equipment-picker"><PackageSearch size={15}/><label className="sr-only" htmlFor="chat-equipment">Модель оборудования</label><select id="chat-equipment" value={model} onChange={event=>setModel(event.target.value)}><option value="">Выбрать оборудование</option>{EQUIPMENT.map(item=><option key={item}>{item}</option>)}</select><ChevronDown size={14}/></div></div></header>{escalationId&&<div className="client-handoff-status" role="status"><Headphones size={17}/><div><strong>Запрос #{escalationId} · {escalationStatuses[escalationStatus]||escalationStatus}</strong><span>Ответ специалиста появится в этом диалоге. Повторно описывать ситуацию не нужно.</span></div><button className="icon-button" aria-label="Обновить ответы специалиста" onClick={()=>conversationId&&void reloadConversation(conversationId).catch(err=>setError(errorMessage(err)))}><RefreshIcon/></button></div>}
 <div className={`chat-scroll ${empty?'is-empty':''}`}>{empty?<section className="chat-welcome"><div className="welcome-overline"><span className="status-dot"/> ВАШЕ ОБОРУДОВАНИЕ. НАША ПОДДЕРЖКА.</div><div className="welcome-symbol"><Sparkles size={34} strokeWidth={1.5}/><span/></div><h1>Сервис рядом.<br/><span>Решение — ближе.</span></h1><p className="welcome-description">Ваш помощник по упаковочному оборудованию.<br/>От первого вопроса до нужной страницы инструкции.</p><div className="starter-grid">{starters.map(({Icon,title,text,prompt})=><button className="starter-card" key={title} onClick={()=>{setInput(prompt);inputRef.current?.focus();}}><div className="starter-icon"><Icon size={20} strokeWidth={1.6}/></div><strong>{title}</strong><span>{text}</span><ArrowUpRight className="starter-arrow" size={16}/></button>)}</div><div className="trusted-note"><FileText size={16}/> Технические рекомендации — с проверяемыми источниками</div></section>:<div className="messages-container">{loading?<div className="loading-state"><Loader2 className="spin" size={22}/> Загружаем диалог</div>:messages.map(message=>{const specialist=['specialist','staff'].includes(message.role),unavailable=modelUnavailable(message);return <article className={`message ${message.role==='user'?'user-message':'assistant-message'} ${specialist?'specialist-message':''}`} key={message.id}>{message.role!=='user'&&<div className="assistant-avatar">{unavailable?<AlertCircle size={16}/>:specialist?<Headphones size={16}/>:<Sparkles size={16}/>}</div>}<div className="message-body">{message.role!=='user'&&<div className="message-author">{unavailable?'Ответ модели не получен':specialist?'Специалист ПОСТЭКС':<>ПОСТЭКС <span>AI</span></>}</div>}<MessagePhotos files={message.attachments}/>{unavailable?<div className="error-banner" role="alert"><AlertCircle size={17}/><MessageContent content={message.content}/></div>:<MessageContent content={message.content}/>}<MessageAttachments files={message.attachments}/>{!unavailable&&!!message.sources?.length&&<><div className="sources-label">ИСТОЧНИКИ</div><SourceCards sources={message.sources} onOpen={setSource}/></>}{message.role!=='user'&&<div className="message-tools"><button className="copy-button" data-tooltip={copied===message.id?'Скопировано':'Скопировать'} title={copied===message.id?'Скопировано':'Скопировать'} aria-label={copied===message.id?'Скопировано':'Скопировать'} onClick={()=>void copy(message)}>{copied===message.id?<Check size={15}/>:<Copy size={15}/>} {copied===message.id?'Скопировано':'Скопировать'}</button>{!unavailable&&<span>Сверяйте рекомендации с инструкцией</span>}</div>}</div></article>;})}{busy&&<article className="message assistant-message"><div className="assistant-avatar"><Sparkles size={16}/></div><div className="thinking"><span/><span/><span/><small>Готовим ответ…</small></div></article>}<div ref={bottomRef}/></div>}</div>
 <div className="composer-area">{error&&<div className="error-banner" role="alert">{error}<button aria-label="Скрыть ошибку" onClick={()=>setError('')}><X size={16}/></button></div>}{notice&&<div className="notice-banner" role="status">{notice}<button onClick={()=>setNotice('')} aria-label="Скрыть уведомление"><X size={16}/></button></div>}<form className="composer" onSubmit={event=>{event.preventDefault();void send();}}><PendingAttachments files={attachments} onRemove={id=>setAttachments(current=>current.filter(file=>file.id!==id))}/><label className="sr-only" htmlFor="chat-input">Ваш вопрос</label><textarea ref={inputRef} id="chat-input" placeholder="Опишите ситуацию или задайте вопрос…" rows={2} value={input} disabled={busy||loading||handoffBusy} onChange={event=>setInput(event.target.value)} onKeyDown={event=>{if(event.key==='Enter'&&!event.shiftKey&&!event.nativeEvent.isComposing){event.preventDefault();void send();}}}/><div className="composer-bottom"><div className="composer-media"><input ref={fileRef} hidden multiple type="file" accept=".pdf,.jpg,.jpeg,.png,.webp,.txt,.md,.mp4,.webm,.mov" onChange={event=>void addFiles(Array.from(event.target.files||[]))}/><button type="button" className="icon-button" title="Прикрепить фото, видео, PDF или текст (до 4 файлов)" aria-label="Прикрепить фото, видео или PDF" disabled={busy||uploading||attachments.length>=4} onClick={()=>fileRef.current?.click()}>{uploading?<Loader2 className="spin" size={19}/>:<Paperclip size={19}/>}</button>{health?.ai_configured&&<button className={`icon-button ${recording?'recording':''}`} type="button" title={recording?'Остановить запись':'Голосовой ввод — сначала проверка текста'} aria-label={recording?'Остановить запись':'Начать голосовой ввод'} disabled={busy||transcribing} onClick={()=>void toggleVoice()}>{transcribing?<Loader2 className="spin" size={19}/>:recording?<Square size={18}/>:<Mic size={19}/>}</button>}<span>{recording?'Идёт запись… Нажмите стоп.':transcribing?'Распознаём речь…':'Фото, видео, PDF · до 4 файлов'}</span></div><button className="send-button" type="submit" aria-label="Отправить вопрос" disabled={(!input.trim()&&!attachments.length)||busy||loading||uploading||recording||transcribing}>{busy?<Loader2 className="spin" size={19}/>:<ArrowUp size={21}/>}</button></div></form><p className="composer-disclaimer">Помощник может ошибаться. Перед работой с оборудованием соблюдайте требования безопасности.</p></div>{source&&<SourceDrawer source={source} onClose={()=>setSource(null)}/>} {handoffOpen&&<div className="login-backdrop"><section className="handoff-dialog" role="dialog" aria-modal="true" aria-labelledby="handoff-title"><button className="icon-button login-close" aria-label="Закрыть запрос специалисту" onClick={()=>setHandoffOpen(false)}><X size={20}/></button><span className="login-icon"><Headphones size={25}/></span><h2 id="handoff-title">Подключим специалиста</h2><p>Передадим вопрос и историю разговора команде. Формат, время и условия помощи сотрудник согласует с вами.</p><form onSubmit={event=>{event.preventDefault();void handoff();}}><label className="field">Какую помощь вы хотите?<select value={requestedAction} onChange={event=>setRequestedAction(event.target.value)}><option value="remote_consultation">Дистанционная консультация</option><option value="onsite_visit">Согласовать выезд</option><option value="commercial">Коммерческий вопрос</option></select></label><label className="field">Что передать специалисту?<textarea rows={3} value={handoffReason} onChange={event=>setHandoffReason(event.target.value)} placeholder="Можно оставить пустым — история диалога уже сохранена"/></label><button className="button primary" disabled={handoffBusy}>{handoffBusy?<Loader2 className="spin" size={17}/>:<Headphones size={17}/>} Передать запрос</button><button type="button" className="button text" onClick={()=>setHandoffOpen(false)}>Продолжить с помощником</button></form></section></div>}</div>
}
function RefreshIcon(){return <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"><path d="M20 8a8 8 0 1 0 1 7M20 3v5h-5"/></svg>}
