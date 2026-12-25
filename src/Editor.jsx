import { useEffect, useState } from 'react';

const defaults = { seconds: 30, count: 1, size: '9:16', style: 'general', subtitles: 'existing',
  audio_mode: 'original', keywords: '', dedupe: false, tracking: false, draft: false };
const choices = [
  ['size', '画幅', { '9:16': '竖屏 9:16', '16:9': '横屏 16:9', '1:1': '方形 1:1' }],
  ['style', '选镜风格', { general: '综合高光', variety: '综艺', story: '叙事', product: '产品', cinema: '电影感' }],
  ['subtitles', '原声字幕', { existing: '同名字幕文件', tiny: '快速识别', small: '精细识别', none: '关闭' }],
  ['audio_mode', '声音', { original: '保留原声', denoise: '降噪', dialogue: '人声增强' }],
];
const flags = [['dedupe', '相似片段去重'], ['tracking', '人脸跟随'], ['draft', '导出剪映草稿']];
const leaf = path => path?.split(/[\\/]/).pop();

function Shots({ plan, render, disabled }) {
  const [groups, setGroups] = useState(plan.outputs);
  const [tab, setTab] = useState(0);
  const clips = groups[tab];
  const update = next => setGroups(groups.map((group, i) => i === tab ? next : group));
  const edit = (index, patch) => update(clips.map((clip, i) => i === index ? { ...clip, ...patch } : clip));
  const move = (index, step) => {
    const next = [...clips];
    next.splice(index + step, 0, ...next.splice(index, 1));
    update(next);
  };
  const seconds = clips.reduce((sum, clip) => sum + Number(clip.out) - Number(clip.in), 0);
  const invalid = groups.some(group => group.some(c => c.in === '' || c.out === '' || Number(c.in) < 0 ||
    Number(c.out) > c.duration || Number(c.out) - Number(c.in) < .03));
  return <section>
    <div className="cut-line"><h3>分镜 · {clips.length} 个镜头</h3>
      <small>{seconds.toFixed(2)} 秒 / 目标 {plan.seconds} 秒 · {plan.width} × {plan.height}</small>
    </div>
    {groups.length > 1 && <div className="cut-kinds cut-tabs">{groups.map((_, index) =>
      <button key={index} type="button" aria-pressed={tab === index} onClick={() => setTab(index)}>第 {index + 1} 条</button>)}</div>}
    <div className="cut-shots">{clips.map((clip, i) => {
      const updateCues = cues => edit(i, { cues });
      return <div className="cut-shot" key={i}>
        <div className="cut-line">
          <strong title={clip.video}>{i + 1}. {leaf(clip.video)}</strong>
          <div className="cut-options">
            <button type="button" disabled={i === 0} onClick={() => move(i, -1)}>上移</button>
            <button type="button" disabled={i === clips.length - 1} onClick={() => move(i, 1)}>下移</button>
            <button type="button" disabled={clips.length === 1} onClick={() => update(clips.filter((_, j) => j !== i))}>删除</button>
          </div>
        </div>
        <div className="cut-grid">
          {['in', 'out'].map(key => <label key={key}>{key === 'in' ? '入点' : '出点'}（秒）
            <input type="number" min="0" max={clip.duration} step="any" value={clip[key]}
              onChange={e => edit(i, { [key]: e.target.value })} />
          </label>)}
          <label className="cut-note">备注<input value={clip.note} maxLength={300}
            onChange={e => edit(i, { note: e.target.value })} /></label>
        </div>
        {clip.cues.map((cue, j) => <label className="cut-cue" key={j}>
          <small>{Math.max(cue.start, clip.in).toFixed(2)} – {Math.min(cue.end, clip.out).toFixed(2)} 秒</small>
          <input value={cue.text} aria-label={'字幕 ' + (j + 1)} onChange={e => updateCues(clip.cues.map((c, k) =>
            k === j ? { ...c, text: e.target.value } : c))} />
          <button type="button" onClick={() => updateCues(clip.cues.filter((_, k) => j !== k))}>移除</button>
        </label>)}
        {!clip.cues.length && <button className="cut-link" type="button" onClick={() =>
          updateCues([{ start: Number(clip.in), end: Number(clip.out), text: '' }])}>＋ 添加本镜字幕</button>}
      </div>;
    })}</div>
    <div className="cut-line cut-actions">
      {invalid ? <small role="alert">请检查所有镜头的入点和出点，出点须在原片内并晚于入点。</small>
        : <small>按当前分镜时长导出</small>}
      <button className="cut-primary" type="button" disabled={disabled || invalid}
        onClick={() => render(groups)}>导出 {groups.length} 条成片</button>
    </div>
  </section>;
}

function Result({ api, result }) {
  const link = path => api.fileURL(path, { download: true });
  return <section>
    <div className="cut-line"><h3>{leaf(result.file)} · {result.seconds} 秒</h3>
      <div className="cut-options"><a download href={link(result.file)}>下载 MP4</a>
        {result.srt && <a download href={link(result.srt)}>下载 SRT</a>}
        <a download href={link(result.cover)}>下载封面</a>
      </div>
    </div>
    <video controls playsInline preload="none" poster={api.fileURL(result.cover)} src={api.fileURL(result.file)} />
    {result.draft && <small className="cut-path">剪映草稿 · {result.draft}</small>}
  </section>;
}

export function Editor({ api, tools, session, folder, setFolder, workspace, busy, children }) {
  const [params, setParams] = useState(defaults);
  const [job, setJob] = useState(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);
  const running = job?.state === 'running';
  const locked = running || sending || busy;
  const field = key => ({ value: params[key], onChange: e => setParams({ ...params, [key]: e.target.value }) });
  useEffect(() => {
    if (sending || (job && !running)) return;
    let active = true;
    let timer;
    async function poll() {
      try {
        const data = await api.get('edit-status?session_id=' + encodeURIComponent(session));
        if (!active) return;
        if (data.plan) {
          const plan = data.plan;
          const size = plan.width === plan.height ? '1:1' : plan.width < plan.height ? '9:16' : '16:9';
          setParams(Object.fromEntries(Object.keys(defaults).map(key => [key, key === 'size' ? size : plan[key]])));
          setFolder(plan.path);
        }
        setJob(data);
        setError('');
        if (data.state === 'running') timer = setTimeout(poll, 900);
      } catch (e) {
        if (active) setError(e.message);
      }
    }
    void poll();
    return () => { active = false; clearTimeout(timer); };
  }, [api, session, running, sending, retry]);
  async function submit(action, outputs) {
    setSending(true);
    setError('');
    try {
      const body = { ...params, session_id: session, action, path: folder.trim(), outputs, id: job?.id };
      setJob(await api.post('edit', body));
    } catch (e) { setError(e.message); }
    finally { setSending(false); }
  }
  const ready = job && !locked && tools && !tools.missing.length && folder.trim();
  const plan = job?.plan;
  const stale = plan && (folder.trim() !== plan.path || Number(params.seconds) !== plan.seconds ||
    Number(params.count) !== plan.count || params.style !== plan.style || params.dedupe !== plan.dedupe ||
    params.keywords.trim() !== plan.keywords || params.subtitles !== plan.subtitles);
  const warnings = new Set([...(job?.plan?.warnings || []), ...(job?.results || []).flatMap(r => r.warnings)]);
  return <>
    <div className="cut-brief">
      <fieldset disabled={locked} className="cut-params">
        {children}
        <div className="cut-grid">
          <label>每条秒数<input type="number" min="1" max="600" {...field('seconds')} /></label>
          <label>出片条数<input type="number" min="1" max="20" {...field('count')} /></label>
          {choices.map(([key, label, options]) => <label key={key}>{label}
            <select className="cut-select" {...field(key)}>{Object.entries(options).map(([value, text]) =>
              <option value={value} key={value}>{text}</option>)}</select>
          </label>)}
          <label className="cut-note">优先保留的台词关键词<input {...field('keywords')} maxLength={300}
            placeholder="多个词用逗号隔开" /></label>
        </div>
        <div className="cut-flags">{flags.map(([key, label]) => <label key={key}>
          <input type="checkbox" checked={params[key]} onChange={e => setParams({ ...params, [key]: e.target.checked })} />{label}
        </label>)}</div>
      </fieldset>
      {tools?.missing.length > 0 && <div role="alert">本机缺少 {tools.missing.join('、')}</div>}
      <div className="cut-line cut-actions">
        <small title={workspace}>保存到 {leaf(workspace || '') || '工作区'} / 成片</small>
        {running ? <button disabled={sending} type="button" className="cut-link" onClick={() => submit('cancel')}>取消任务</button> : <>
          <button type="button" className="cut-link" disabled={!ready} onClick={() => submit('plan')}>生成分镜</button>
          <button type="button" className="cut-primary" disabled={!ready} onClick={() => submit('auto')}>直接出片</button>
        </>}
      </div>
    </div>
    {error && <div role="alert">{error} {(!job || running) && <button type="button" onClick={() => setRetry(retry + 1)}>重新读取</button>}</div>}
    {job?.message && <div className="cut-status" role={job.state === 'error' ? 'alert' : 'status'}>
      {running && <progress />} {job.message}</div>}
    {[...warnings].map(w => <small key={w} className="cut-path">{w}</small>)}
    {job?.results?.map(result => <Result api={api} result={result} key={result.file} />)}
    {stale && <small className="cut-path">素材或选镜条件已改变，请重新生成分镜。</small>}
    {plan && <Shots key={job.id} plan={plan} disabled={locked || stale} render={outputs => submit('render', outputs)} />}
  </>;
}
