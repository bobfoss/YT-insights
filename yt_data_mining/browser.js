(() => {
  'use strict';
  const api = window.YTLibraryBrowserPlugins;
  if (!api || api.apiVersion !== 2 || api.features?.browserPages !== 1) return;
  const periods = {week:'Past week',month:'Past month',year:'Past year',all:'All time',custom:'Custom dates'};
  const scopes = {video:'Videos',music:'Music',all:'Videos + Music',short:'Shorts',livestream:'Livestreams'};
  const sorts = {time:'Estimated time',watches:'Watches',delay:'First-watch delay',completion:'Observed completion',repeats:'Repeat visits',title:'Channel name'};
  const defaults = {period:'year',scope:'video',measure:'time',tab:'activity',sort:'time',channel:'',bucket:'',start:'',end:'',offset:'0',channel_page:'0'};
  const time = seconds => {
    if (seconds === null || seconds === undefined) return 'Unknown';
    const minutes = Math.round(seconds / 60);
    if (seconds > 0 && minutes === 0) return '<1m';
    return minutes >= 60 ? `${Math.floor(minutes / 60).toLocaleString()}h ${minutes % 60}m` : `${minutes}m`;
  };
  const percentage = value => value > 0 && value < 0.1 ? '<0.1%' : `${value.toFixed(1)}%`;
  const percent = (a,b) => b ? percentage(a / b * 100) : 'Unknown';
  const share = row => row.share === null ? 'Unknown' : percentage(row.share * 100);
  const date = value => new Date(`${value}T12:00:00Z`);
  const iso = value => value.toISOString().slice(0,10);
  const dateLabel = value => date(value).toLocaleDateString(undefined,{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'});
  const monthLabel = value => date(value).toLocaleDateString(undefined,{month:'long',year:'numeric',timeZone:'UTC'});
  let popoverSerial = 0;

  function mount(root, host) {
    const esc = host.ui.escapeHtml;
    root.className = 'ytdm-page';
    const options = values => Object.entries(values).map(([key,label]) => `<option value="${key}">${label}</option>`).join('');
    root.innerHTML = `
      <div class="ytdm-tabs" role="tablist" aria-label="Insights views">
        <button type="button" role="tab" data-tab="activity" aria-selected="true">Activity</button>
        <button type="button" role="tab" data-tab="channels" aria-selected="false">Channels</button>
      </div>
      <div class="ytdm-controls">
        <label>Period<select data-control="period">${options(periods)}</select></label>
        <label>Content<select data-control="scope">${options(scopes)}</select></label>
        <label data-measure-label>Calendar measure<select data-control="measure"><option value="time">Estimated time</option><option value="watches">Watches</option></select></label>
        <label>Channel sort<select data-control="sort">${options(sorts)}</select></label>
        <label data-custom hidden>From<input type="date" data-control="start"></label>
        <label data-custom hidden>Through<input type="date" data-control="end"></label>
        <button type="button" data-refresh>Refresh analysis</button>
      </div>
      <div data-notice role="status" aria-live="polite" class="ytdm-muted"></div>
      <div data-warning role="status" class="ytdm-warning" hidden></div>
      <section class="ytdm-block" aria-live="polite"><div data-range class="ytdm-period-label"></div><div data-summary class="ytdm-summary"></div><p data-coverage class="ytdm-muted"></p></section>
      <div data-selection class="ytdm-actions" hidden><span data-selection-label></span><button type="button" data-clear-channel>Show all channels</button></div>
      <section data-activity class="ytdm-block">
        <div data-calendar aria-label="Watching activity calendar"></div>
        <div class="ytdm-legend"><span><i class="ytdm-key" aria-hidden="true"></i>No recorded watches</span><span><i class="ytdm-key ytdm-key-more" aria-hidden="true"></i>More activity</span><span data-time-legend><i class="ytdm-key ytdm-key-unknown" aria-hidden="true"></i>Time unknown · dot: partial evidence</span></div>
        <div data-undated class="ytdm-actions" hidden></div>
      </section>
      <section class="ytdm-block"><h3 data-table-title>Channels</h3><div data-table class="ytdm-table-wrap"></div><div data-channel-pager class="ytdm-actions"></div></section>
      <section data-detail class="ytdm-block ytdm-detail" hidden></section>
      <details><summary>How these estimates work</summary>
        <p>Estimated watch time is video duration × the progress saved for that history occurrence. It represents content time, not measured elapsed viewing time. Seeking, playback speed, and resumed sessions can affect it. Repeat visits are not proof of complete rewatches.</p>
        <p>Unknown progress or duration is excluded. Coverage counts usable occurrences, not the fraction of actual minutes captured. Channel shares use all estimated time in the selected period/content, including unknown channels; selecting a channel does not change that denominator. Missing progress can underrepresent a channel.</p>
        <p>Livestream progress can mean reaching the live edge. Stream visits enter time and completion estimates only when timestamps establish a visit after the broadcast ended. Other stream visits still count as watches.</p>
        <p>First-watch delay uses observed videos released during the selected period and the first recorded watch across all saved history. Only exact timestamps without an earlier date-only watch enter hourly measures. Stored upload/publication times are provisional release evidence. Averages and completion rates use known progress; no history entry is assumed complete.</p>
        <p>Video/Music overlap is reconciled once. Music-only observations often lack progress and therefore have unknown time. All time includes undated records separately; calendar totals exclude them. Dates follow the configured display timezone.</p>
      </details>`;
    const el = selector => root.querySelector(selector);
    let state = {...defaults}, payload = null, serial = 0, disposed = false;
    const listen = (node,type,fn) => node.addEventListener(type,fn,{signal:host.signal});
    const query = () => Object.fromEntries(Object.entries(state).filter(([,value])=>value !== ''));
    function navigate(change, replace = false) {
      state = {...state,offset:'0',...change};
      if (change.scope || change.period || change.start || change.end) { state.bucket='';state.channel_page='0'; }
      if (change.scope) state.channel='';
      host.navigate(query(),replace);
      const saved = Object.fromEntries(['period','scope','measure','tab','sort','start','end'].map(key=>[key,state[key]]));
      host.savePreferences(saved).catch(error=>{if(!disposed)el('[data-notice]').textContent=error.message;});
    }
    function button(bucket,label,row,max) {
      const facts=row||{watches:0,estimable:0,estimated_seconds:0};
      const value=state.measure==='watches'?facts.watches:(facts.estimated_seconds||0);
      const level=value?Math.min(4,Math.max(1,Math.ceil(value/Math.max(1,max)*4))):0;
      const evidence=state.measure==='watches'?'counts':!facts.watches?'none':!facts.estimable?'unknown':facts.estimable<facts.watches?'partial':'full';
      const description=`${bucket}: ${facts.watches} watches, ${time(facts.estimated_seconds)} estimated, ${facts.estimable}/${facts.watches} with evidence`;
      return `<button type="button" class="ytdm-day" data-bucket="${bucket}" data-level="${level}" data-evidence="${evidence}" aria-pressed="${state.bucket===bucket}" title="${esc(description)}" aria-label="${esc(description)}">${label}</button>`;
    }
    function calendar(data) {
      const daily=new Map(data.daily.map(row=>[row.date,row]));
      const max=Math.max(1,...data.daily.map(row=>state.measure==='watches'?row.watches:row.estimated_seconds||0));
      const start=data.start||data.first_date, end=data.end;
      if(state.period==='all'||(date(end)-date(start))/86400000>400) {
        const monthly=new Map(data.monthly.map(row=>[row.date,row]));
        const top=Math.max(1,...data.monthly.map(row=>state.measure==='watches'?row.watches:row.estimated_seconds||0));
        let html='<div class="ytdm-calendar-years">';
        for(let year=Number(start.slice(0,4));year<=Number(end.slice(0,4));year++) {
          html+=`<div class="ytdm-month"><h3>${year}</h3><div class="ytdm-year-months">`;
          for(let month=1;month<=12;month++) {
            const key=`${year}-${String(month).padStart(2,'0')}`;
            if(key<start.slice(0,7)||key>end.slice(0,7))continue;
            html+=button(key,date(key+'-01').toLocaleDateString(undefined,{month:'short',timeZone:'UTC'}),monthly.get(key),top);
          }
          html+='</div></div>';
        }
        return html+'</div>';
      }
      const years=(date(end)-date(start))/86400000>90;
      let grid='';
      if(years) {
        grid='<div class="ytdm-year-desktop"><div class="ytdm-year-axis">';
        for(let i=0;i<12;i++)grid+=`<span>${new Date(date(start).getTime()+i*30.4*86400000).toLocaleDateString(undefined,{month:'short',timeZone:'UTC'})}</span>`;
        grid+='</div><div class="ytdm-year-grid">';
        grid+='<span></span>'.repeat((date(start).getUTCDay()+6)%7);
        for(let day=date(start);iso(day)<=end;day=new Date(day.getTime()+86400000))grid+=button(iso(day),'',daily.get(iso(day)),max);
        grid+='</div></div>';
      }
      grid+=`<div class="ytdm-calendar-months ${years?'ytdm-year-mobile':''}">`;
      for(let month=start.slice(0,7);month<=end.slice(0,7);) {
        const first=date(month+'-01'),offset=(first.getUTCDay()+6)%7;
        const count=new Date(Date.UTC(first.getUTCFullYear(),first.getUTCMonth()+1,0)).getUTCDate();
        grid+=`<div class="ytdm-month"><h3>${esc(monthLabel(month+'-01'))}</h3><div class="ytdm-day-grid">`;
        grid+=['Mon','Tue','Wed','Thu','Fri','Sat','Sun'].map(day=>`<span class="ytdm-day-label">${day}</span>`).join('');
        grid+='<span></span>'.repeat(offset);
        for(let day=1;day<=count;day++) {
          const key=`${month}-${String(day).padStart(2,'0')}`;
          grid+=key<start||key>end?'<span></span>':button(key,String(day),daily.get(key),max);
        }
        grid+='</div></div>';
        month=iso(new Date(Date.UTC(first.getUTCFullYear(),first.getUTCMonth()+1,1,12))).slice(0,7);
      }
      return grid+'</div>';
    }
    function table(data) {
      const comparison=state.tab==='channels',page=Math.max(0,Number(state.channel_page)||0);
      const rows=data.channels.slice(page*50,(page+1)*50);
      el('[data-table-title]').textContent=comparison?'Channel comparison':'Share of estimated time';
      const heading=comparison?'<th>Watches</th><th>First watch¹</th><th>Within 24h¹</th><th>100% observed²</th><th>Repeat visits³</th>':'<th>Estimated time</th><th>Share</th><th>Time evidence</th>';
      el('[data-table]').innerHTML=`<table><thead><tr><th>Channel</th>${heading}</tr></thead><tbody>${rows.map(row=>`<tr><td><button type="button" class="ytdm-channel" data-channel="${esc(row.id)}" aria-pressed="${state.channel===row.id}">${esc(row.title)}</button></td>${comparison?
        `<td>${row.watches.toLocaleString()}</td><td>${row.delay_hours===null?'Unknown':row.delay_hours<24?row.delay_hours.toFixed(1)+'h':(row.delay_hours/24).toFixed(1)+'d'}<br><span class="ytdm-muted">${row.delay_sample}/${row.release_sample} observed releases timed</span></td><td>${percent(row.within_day,row.delay_sample)}<br><span class="ytdm-muted">${row.within_day}/${row.delay_sample}</span></td><td>${percent(row.complete,row.progress_known)}<br><span class="ytdm-muted">${row.complete}/${row.progress_known} known<br>${row.mean_progress===null?'Unknown':row.mean_progress.toFixed(1)+'%'} average progress</span></td><td>${percent(row.repeat_videos,row.distinct_videos)}<br><span class="ytdm-muted">${row.repeat_videos}/${row.distinct_videos} videos</span></td>`:
        `<td>${time(row.estimated_seconds)}</td><td>${share(row)}${row.share===null?'':`<span class="ytdm-share-track"><span class="ytdm-share-fill" style="width:${row.share*100}%"></span></span>`}</td><td>${row.estimable}/${row.watches}<br><span class="ytdm-muted">${percent(row.estimable,row.watches)}</span></td>`}</tr>`).join('')}</tbody></table>${rows.length?'':'<p class="ytdm-muted">No recorded watches in this selection.</p>'}${comparison?'<p class="ytdm-muted">¹ Observed videos released in this period; exact timestamps only, provisional publication evidence. ² Visits with known progress. ³ Videos with multiple visits within this period; resumes can count.</p>':''}`;
      el('[data-channel-pager]').innerHTML=data.channels.length>50?`<button type="button" data-channel-page="${page-1}" ${page===0?'disabled':''}>Previous channels</button><span class="ytdm-muted">${page*50+1}–${Math.min((page+1)*50,data.channels.length)} of ${data.channels.length}</span><button type="button" data-channel-page="${page+1}" ${(page+1)*50>=data.channels.length?'disabled':''}>Next channels</button>`:'';
    }
    function details(data) {
      const target=el('[data-detail]');
      target.hidden=!state.bucket;
      if(!state.bucket)return;
      const detail=data.detail;
      target.innerHTML=`<div class="ytdm-actions"><h3>${esc(state.bucket==='undated'?'Undated watches':state.bucket.length===7?monthLabel(state.bucket+'-01'):dateLabel(state.bucket))}</h3><span class="ytdm-muted">${detail.total.toLocaleString()} occurrences</span><button type="button" data-close-detail>Close</button></div><div class="ytdm-table-wrap"><table><thead><tr><th>Video / channel</th><th>Watch date</th><th>Progress</th><th>Estimated time</th></tr></thead><tbody>${detail.rows.map(row=>`<tr><td>${row.video_id?`<a href="${host.ui.localVideoHref(row.video_id)}">${esc(row.title||row.video_id)}</a>`:esc(row.title)}<br><span class="ytdm-muted">${esc(row.channel_title)}</span></td><td>${row.watched_at?esc(host.ui.formatTime(row.watched_at)):esc(row.watch_date||'Undated')}</td><td>${row.progress===null?'Unknown':row.progress+'%'}</td><td>${time(row.estimate_seconds)}${row.exclusion?`<br><span class="ytdm-muted">${esc(row.exclusion)}</span>`:''}</td></tr>`).join('')}</tbody></table></div>${detail.total>50?`<div class="ytdm-actions"><button type="button" data-offset="${Math.max(0,detail.offset-50)}" ${detail.offset===0?'disabled':''}>Previous watches</button><span>${detail.offset+1}–${Math.min(detail.offset+50,detail.total)}</span><button type="button" data-offset="${detail.offset+50}" ${detail.offset+50>=detail.total?'disabled':''}>Next watches</button></div>`:''}`;
    }
    function render(data) {
      const total=data.total;
      root.querySelectorAll('[data-tab]').forEach(button=>button.setAttribute('aria-selected',String(button.dataset.tab===state.tab)));
      root.querySelectorAll('[data-control]').forEach(input=>{input.value=state[input.dataset.control];});
      root.querySelectorAll('[data-custom]').forEach(label=>{label.hidden=state.period!=='custom';});
      el('[data-measure-label]').hidden=state.tab!=='activity';
      el('[data-activity]').hidden=state.tab!=='activity';
      el('[data-range]').textContent=`${dateLabel(data.start||data.first_date)} – ${dateLabel(data.end)}`;
      el('[data-summary]').innerHTML=`<span><strong>${total.watches.toLocaleString()}</strong> recorded watches</span><span><strong>${total.distinct_videos.toLocaleString()}</strong> distinct videos</span><span><strong>${time(total.estimated_seconds)}</strong> estimated time</span>`;
      el('[data-coverage]').textContent=`${total.estimable.toLocaleString()}/${total.watches.toLocaleString()} watches have usable time evidence (${percent(total.estimable,total.watches)}). ${total.watches-total.estimable} excluded. ${data.timezone}; current day is incomplete.`;
      const message=data.cache.last_error||(!data.cache_ready?'No complete history export is available yet.':'');
      el('[data-warning]').hidden=!message;el('[data-warning]').textContent=message;
      el('[data-notice]').textContent=data.cache.as_of?`Analysis checked ${host.ui.formatTime(data.cache.checked_at||data.cache.as_of)}`:'No analysis yet';
      const selected=data.channels.find(row=>row.id===state.channel);
      el('[data-selection]').hidden=!state.channel;
      el('[data-selection-label]').textContent=`${selected?.title||'Selected channel'} · ${time(data.selected.estimated_seconds)} · ${selected?share(selected):'Unknown'} of the selected period’s estimated time`;
      el('[data-calendar]').innerHTML=calendar(data);
      el('[data-time-legend]').hidden=state.measure!=='time';
      el('[data-undated]').hidden=!data.undated.watches;
      el('[data-undated]').innerHTML=`<button type="button" data-bucket="undated">${data.undated.watches} undated watches · ${time(data.undated.estimated_seconds)} estimated</button>`;
      table(data);details(data);
    }
    async function update({params}, force = false) {
      const generation=++serial;
      state={...defaults,...host.preferences()};
      for(const key of Object.keys(defaults))if(params.has(key))state[key]=params.get(key);
      if(!periods[state.period])state.period='year';
      if(!scopes[state.scope])state.scope='video';
      if(!sorts[state.sort])state.sort='time';
      if(!['activity','channels'].includes(state.tab))state.tab='activity';
      if(!['time','watches'].includes(state.measure))state.measure='time';
      if(state.period==='custom'&&(!state.start||!state.end)) {
        state.start=payload?.start||payload?.today||iso(new Date());state.end=payload?.end||iso(new Date());
      }
      root.querySelectorAll('[data-control]').forEach(input=>{input.value=state[input.dataset.control];});
      root.querySelectorAll('[data-custom]').forEach(label=>{label.hidden=state.period!=='custom';});
      el('[data-notice]').textContent=force?'Refreshing local analysis…':'Loading insights…';
      root.setAttribute('aria-busy','true');
      try {
        const result=force?await host.postJson('refresh',{},query()):await host.requestJson('analysis',query());
        if(disposed||generation!==serial)return;
        payload=result;render(result);
      } catch(error) {
        if(disposed||generation!==serial)return;
        el('[data-warning]').hidden=false;el('[data-warning]').textContent=error.message;
        el('[data-notice]').textContent='Previous analysis retained.';
      } finally { if(!disposed&&generation===serial)root.removeAttribute('aria-busy'); }
    }
    listen(root,'change',event=>{
      const key=event.target.dataset.control;
      if(!key)return;
      const change={[key]:event.target.value};
      if(key==='period'&&change.period==='custom'){change.start=payload?.start||payload?.today;change.end=payload?.end;}
      navigate(change);
    });
    listen(root,'click',event=>{
      const target=event.target.closest('button');if(!target||target.disabled)return;
      if(target.dataset.tab)navigate({tab:target.dataset.tab});
      else if(target.dataset.channel)navigate({channel:target.dataset.channel,bucket:'',tab:'activity'});
      else if(target.dataset.bucket)navigate({bucket:target.dataset.bucket});
      else if(target.hasAttribute('data-clear-channel'))navigate({channel:'',bucket:''});
      else if(target.hasAttribute('data-close-detail'))navigate({bucket:''});
      else if(target.hasAttribute('data-channel-page'))navigate({channel_page:target.dataset.channelPage});
      else if(target.hasAttribute('data-offset'))navigate({offset:target.dataset.offset});
      else if(target.hasAttribute('data-refresh'))void update({params:new URLSearchParams(query())},true);
    });
    return {update,destroy:()=>{disposed=true;serial++;}};
  }

  api.register({id:'data_mining',page:{capability:'insights',mount},entityCards:{
    capability:'insights',kinds:['channel'],
    prepare:async(entities,host)=>host.requestJson('channel-summaries',{id:entities.map(entity=>entity.id)}),
    render:(entity,prepared,host)=>{
      const row=prepared?.summaries?.[entity.id];if(!row)return null;
      const wrapper=document.createElement('span');wrapper.className='ytdm-card-summary';
      const trigger=document.createElement('button');trigger.type='button';
      trigger.textContent=`▦ Insights · ${row.share===null?row.watches+' watches':share(row)+' of estimated time'} · Past month`;
      trigger.setAttribute('aria-expanded','false');
      const popover=document.createElement('div');popover.className='ytdm-card-popover';popover.setAttribute('popover','auto');
      popover.id=`ytdm-popover-${++popoverSerial}`;trigger.setAttribute('popovertarget',popover.id);
      const info=document.createElement('p');info.textContent=`${time(row.estimated_seconds)} estimated · ${row.estimable}/${row.watches} with time evidence · ${row.repeat_videos}/${row.distinct_videos} videos with repeat visits.`;
      const delay=document.createElement('p');delay.textContent=`First-watch delay: ${row.delay_hours===null?'unknown':row.delay_hours.toFixed(1)+'h median'} · ${row.delay_sample}/${row.release_sample} observed recent releases timed (provisional).`;
      const freshness=document.createElement('p');freshness.className='ytdm-muted';freshness.textContent=prepared.warning||`Analyzed ${host.ui.formatTime(prepared.as_of)}`;
      const link=document.createElement('a');link.href=host.status.browserPage.path+'?'+new URLSearchParams({channel:entity.id,period:'month',scope:'video'});link.textContent='Open channel insights';
      popover.append(info,delay,freshness,link);wrapper.append(trigger,popover);
      trigger.addEventListener('click',()=>{
        const rect=trigger.getBoundingClientRect();popover.style.left=`${Math.max(12,Math.min(rect.left,window.innerWidth-352))}px`;popover.style.top=`${Math.min(rect.bottom+6,window.innerHeight-180)}px`;
      });
      popover.addEventListener('toggle',event=>{trigger.setAttribute('aria-expanded',String(event.newState==='open'));});
      return {secondaryMetadata:[wrapper]};
    },
  }});
})();
