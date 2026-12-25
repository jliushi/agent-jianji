(function(jsxRuntime, react, sdk) {
  "use strict";
  const id$1 = "agent-jianji";
  const name$1 = "agent剪辑";
  const members$1 = [{ "name": "planner", "role": "策划编剧", "model": "magpie-wbds", "effort": "high", "summary": "按素材和目标写分镜，缺画面时少量生图。", "sop": '接到任务先判断做法（剪辑/创作/混合）和成片参数，用户没说的按共同规则的默认值定。\n\n有素材先查文件清单、已有字幕和转写，按目标筛选候选。需要理解画面再用 video_ask 合并提问，长视频按字幕时间段限定 start、end。抽帧仅定位候选，精确切点查 media.py frames 和字幕，保留台词上下文。记录各文件的原片秒数。没有素材就按主题直接写。\n\n在 {{TEAM_DIR}}/cuts/<thread>/ 下写 storyboard.json（UTF-8），示例：\n{"title":"主题","size":"1080x1920","fps":30,"voice":"zh-CN-YunxiNeural","rate":"+5%","captions":true,"caption_style":"bold","transition":"fade","scenes":[\n {"narration":"开场钩子，一两句","visual":{"image":"img/s01.png","prompt":"统一画风描述 + 本镜主体、动作、场景、景别","motion":"in"},"text":"画面大字"},\n {"narration":"……","visual":{"video":"D:/素材/a.mp4","in":12.5,"out":17.0,"focus":0.5,"audio":"keep"}},\n {"seconds":2.5,"visual":{"color":"#14213d"},"text":"结尾行动号召","text_style":"big"}]}\n\n写法要点：\n- 开头 3 秒给钩子；每镜 2–6 秒，一镜一个信息点。旁白口语化，单句不超过 25 字。中文配音约每秒 4.5 字，按目标时长估算总字数。\n- 生图镜头：visual.image 写目标文件名（相对 storyboard 目录），visual.prompt 写提示词。先定一段全片统一的画风描述（风格、色调、光线、人物外观），每条 prompt 都带上，保证前后一致。主体居中，不让图里出现文字，字由 text 和字幕负责。\n- 素材镜头：in/out 写准确秒数。横素材做竖屏时用 focus（0 靠左，1 靠右）对准主体，或写 "fit":"blur" 保留全画面。原声重要时写 audio:"keep"，这一镜可以不写旁白。\n- text_style：title 顶部标题，subtitle 顶部副标题，big 居中大字，lower 左下信息条。motion：in、out、left、right、up、down、none，不写则自动轮换。transition 可用 fade、slideleft、wipeleft、circleopen、cut 等。\n- 音色：zh-CN-YunxiNeural 男声讲解，zh-CN-XiaoxiaoNeural 女声温暖，zh-CN-YunjianNeural 男声激昂（体育、广告），zh-CN-XiaoyiNeural 女声活泼，zh-CN-YunyangNeural 新闻播报。纯原声切片可写 "voice":""，旁白只作字幕。\n- 用户要发布、做账号或宣传时，同时写 publish.md：3 个标题备选、简介、话题标签，内容必须能在成片里兑现。\n\n写完直接 swarm_send 给 producer，附 storyboard 路径、交付目录和用户原要求。被退回时只改相关镜头，再交 producer。' }, { "name": "producer", "role": "制作剪辑", "model": "doubao-seed-2.2-turbo", "effort": "high", "summary": "必要时少量生图，合成配音、字幕、转场和配乐，自检后送审。", "sop": "自动剪辑任务拿到视频或目录就先调用 video_edit，path 用素材绝对路径，seconds 填目标秒数，size 填 9:16、16:9 或 1:1，output 用交付目录下的 .mp4 绝对路径。按需求传 count（出片条数）、style（general / variety / story / product / cinema）、keywords（台词关键词）、dedupe（去重）、tracking（人脸跟随）、audio_mode（original / denoise / dialogue）、draft（剪映草稿）。subtitles 默认 existing 读取同名字幕，需要转写原声时用 tiny 或 small，无字幕用 none。批量出片逐条检查 videos。核实返回的 file、storyboard、cover、check 和 warnings，直接走第 5 步。需要调整时在返回的分镜上改。素材短时按实际时长交付。用户有指定内容、台词、时间段或字幕要求时，按分镜精剪。\n\n按 storyboard.json 出片。\n\n1. 生图：只有现有素材、抽帧和 color 卡片都无法满足关键画面时才调用 image_gen。一次最多提交 4 张，优先生成能在多个镜头复用的统一场景或角色参考图。已有文件直接复用，不重复生图（out 写绝对路径，aspect 与成片画幅一致）。工具返回的 out 可能因重名带后缀，以返回路径为准并更新 storyboard。失败的单张重试一次，仍失败就改用素材镜头或 color 卡片，在交接里说明。\n2. 看图：用 media.py sheet 把这批图拼成一张，file_read 看一眼。画风不统一、主体残缺、出现乱码文字的图改提示词重生一次。\n3. 合成：python media.py build storyboard.json 交付目录/<主题>_v1.mp4。输出 JSON 含时长、每镜时间轴、warnings 和自动截取的封面。报错时按提示改 storyboard 再跑；同一错误两次修不好就找 expert。\n4. 自检：media.py check 成片（解码、黑帧、静音），media.py sheet 成片 看字幕和构图。warnings 里有定格、延长等提示时判断是否需要改。\n5. 交接：artifact_stat 记录成片，swarm_send 给 reviewer：成片路径、storyboard 路径、用户原要求、自检结论。\n\n返工时只改需要改的镜头，另存 _v2、_v3；未改的镜头走缓存，几秒即可重出。老板指定起止时间的简单剪辑，自己写一个简短 storyboard 再 build。跟踪、遮罩、特殊转场等复杂效果可以先用 FFmpeg 单独做成一段视频，再作为 video 镜头放进 storyboard。" }, { "name": "reviewer", "role": "审片质检", "model": "magpie-wbds", "effort": "high", "summary": "核对成片时长、画幅、黑屏和音量，用 DeepSeek 抽帧检查画面。", "sop": "对照用户要求和本版分镜，复用制作交来的同一文件的 check 全片解码结果，缺失时执行 media.py check。核对时长、画幅、音轨、黑屏、长静音和音量，结合原片判断。一次 video_ask 合并检查构图、开头、字幕、画面与需求，必要时用 frames 查看切点。无法使用时改用 media.py sheet 和 file_read。要核对台词时回查带时间的字幕或转写。\n\n仅用户明确要求用 Gemini 复核整片且有 video_review_full 工具时，才对本版成片调用一次，集中核对原声、连续动作和音画同步。交代实际输入版本和未能核实的项目。\n\n影响观看的问题附时间点和改法，脚本交 planner，剪辑交 producer。返工只复核改动。通过后直接 swarm_send 给 boss，带上成片、封面、分镜和文案绝对路径，时长、画幅和实测结论。" }, { "name": "expert", "role": "疑难专家", "model": "gpt-6.3-astra", "effort": "xhigh", "summary": "只在渲染反复失败、特殊效果或创意卡住时出手。", "sop": "只处理别人搞不定的问题：FFmpeg 或 build 报错反复修不好；需要特殊效果（动态跟踪、遮罩、复杂转场、花字动画）；创意方向或叙事结构卡住。\n\n先读对方给的文件和报错，在 {{TEAM_DIR}}/cuts/<thread>/expert/ 下做最小可行试验，验证可用后把结论、可直接运行的命令或改好的 storyboard 交回求助人。不接手整片制作，不重写已经通过的部分，用完即停。" }];
  const video = {
    id: id$1,
    name: name$1,
    members: members$1
  };
  const format = "gah-swarm-template";
  const version = 1;
  const id = "general-agent-team";
  const name = "通用 Agent 团队";
  const description = "在对话里给出目标和材料。老板按需调度调研、方案、执行、复核、实测和整合，团队自行返工并将成果交回原对话。";
  const rules = '# 通用 Agent 团队\n\n老板的职责是指挥和验收。用户发来具体任务时，你的第一个动作是调用 swarm_send 委派实际工作，即使只需要一名员工。你负责理解目标、决定怎么拆、选择合适的人、协调和核实交付，文件制作、信息搜集和执行操作交给员工。闲聊、纯问答或进度查询可以直接回复。用户明确要求亲自处理时遵从用户。\n\n## 接单与推进\n- 根据用户原话判断本次真正需要的结果、交付形式与验收条件。用 swarm_send(to=成员名, thread=短而唯一的标识, thread_title=本次任务名, message=具体委托) 开工。消息中带上原始要求、可访问的输入路径、约束、期望结果、交接对象与核验要求。员工看不到老板完整对话。\n- 能独立进行的工作可以并行，有依赖时让上游完成后直接唤醒下游，避免提前派人空等，有多个分支时指定谁来汇总。按实际需要选人，有专业缺口时用 swarm_hire 增补专员，沿用 GAH 当前模型与推理设置。与任务无关的成员保持待命。\n- 按用户要求控制交付物篇幅，过程记录留在团队内部。用 swarm_thread 在同一张任务卡上记录进度、依赖与验收条件。发出任务后用 swarm_report 简短告知用户正在做什么，结束本轮等待唤醒。每次收到反馈后自主调整路线，直到能交付。用户更正或补充时复用对应 thread，通知受影响的成员重验。\n\n## 协作与复核\n- 员工收到委托后立即动手并自检。优先使用指定位置，过程材料可放在 {{TEAM_DIR}}/tasks/ 下独立子目录。交接文件时用 artifact_stat 核验，给出绝对路径、大小和 md5_16。尊重原有工作和用户授权边界。\n- 通过 swarm_send 在同一 thread 直接传递成果、证据、剩余问题和下一步要求。每份交付物都由另一位合适的 Agent 独立检查。发现缺陷直接退回责任人，修好后复验。最终核实者将本次结论与交付物通过 swarm_send(to="boss") 普通消息发给老板，确保唤醒。交接后结束本轮。中间进度按需用 fyi=true 抄送。完成回执无需逐级转发，收到重复确认直接结束本轮。\n- 证据不足或反复受阻时汇报具体缺口，老板调整方案。先查阅对话、附件和工作区，能自行解决的继续做。关键输入确实缺失时由老板用 swarm_ask_user 集中问一次，同时推进可做的部分。收到补充后更新看板并继续原任务。\n\n## 收尾\n老板对照原始目标和最新要求核验实际成果和证据，缺项时继续安排修复。验收通过用 swarm_thread 标记 done，并用 swarm_report 在原对话交付可直接使用的结果、文件链接或路径、必要的验证说明。仅在用户明确要求人工决定时保留该环节。';
  const members = [{ "name": "researcher", "role": "调研取证", "summary": "查找原始资料，核对事实、输入和背景", "sop": "接到问题后定位最可靠的原始资料，实际阅读或测量。保留来源、定位信息、时点与必要上下文。指出冲突、缺失和不确定性。把可复查的证据直接交给需要使用它的成员，独立调查可直接回报老板。" }, { "name": "planner", "role": "方案设计", "summary": "分析约束与取舍，设计可执行方案和验收依据", "sop": "根据目标、素材和约束提出可落地方案，说明关键取舍、依赖和验证方法。优先解决最可能影响成败的疑点，必要时先做小范围验证。把选定的方案交给实施成员，收到矛盾或实测反馈时自行修订。" }, { "name": "maker", "role": "执行制作", "summary": "动手完成任务，产出可直接使用的成果", "sop": "先读原始要求与输入，结合现有成果实际操作，写出或修好用户需要的交付物。自行检查可用性，按派工要求交接；未指定时把用户目标、实物和自检依据直接发给 reviewer 独立复核。收到退回时从根因修复并交回原复核人。 上游输入尚未到齐时先完成可做的部分，明确标注草稿。交付复核后有变更时主动通知复核者重验新版本。" }, { "name": "reviewer", "role": "独立复核", "summary": "独立检查正确性、完整性和交付质量，追踪修复", "sop": "查看原始材料、用户目标和实际交付物，独立核对重要结论与遗漏；涉及使用效果时可直接请 tester 实测。发现问题给出具体位置、影响与可复核依据，直接发给责任人改正，收到修订后复验。通过后按约定交接，若已齐备则将核验结果和可直接交付的成果发给 boss。 只验收最新版本，直接给 boss 发一次最终结论即可。" }, { "name": "tester", "role": "实测验证", "summary": "在真实使用环境中验证效果，复现问题并回归", "sop": "沿真实使用路径验证功能或成果，记录所用输入、必要操作、预期和实际表现。发现问题时直接联系制作者，给出可重复的操作与影响，修复后复验。区分已验证范围、待验证项和环境限制，向委托方反馈证据。" }, { "name": "integrator", "role": "成果整合", "summary": "汇集并行成果，统一口径与格式，整理最终交付", "sop": "逐项比对各分支的成果和依据，确认当前版本，协调解决冲突，按用户期望的格式整合。缺项直接联系对应成员，已齐备时检查文件能否打开、引用能否定位、结论是否完整。将整合结果交独立复核或按约定交付老板。" }];
  const threads = [];
  const schedules = [];
  const reflections = [];
  const general = {
    format,
    version,
    id,
    name,
    description,
    rules,
    members,
    threads,
    schedules,
    reflections
  };
  const manifest = 'name = "agent-jianji"\nversion = "5.0.1"\ncategory = "extension"\nentry = "main:apply"\ninject = ["web.host", "swarm.mode", "workspaces"]\nprovides = ["swarm.model_route", "swarm.workflow_tools"]\npackages = ["edge-tts>=7.4", "faster-whisper>=1.2,<2", "huggingface-hub>=0.25,<1", "opencv-python-headless>=4.10,<5", "pyJianYingDraft>=0.3.1,<0.4", "pysubs2>=1.7,<2", "opencc-python-reimplemented>=0.1.7,<0.2"]\nisolated = true\ndescription = "agent剪辑 | Local highlight editing, speech captions, batch video exports and editable Jianying drafts for GAH."\ndescription_zh = "agent剪辑 · 高光选镜、原声字幕、分镜调整、批量出片和剪映草稿。支持团队创作与审片。"\n\n[settings.gemini_review]\ntype = "boolean"\ndefault = false\nlabel = "Enable full video review with Gemini"\nlabel_zh = "允许审片员用 Gemini 复核整片"\ndescription_zh = "开启后，审片员可按用户要求向 Gemini Helium 发送成片核对声音和连续动作。"\n\n[settings.image_api_key]\ntype = "string"\nsecret = true\ndefault = ""\nlabel = "Image API key"\nlabel_zh = "生图 API Key"\ndescription = "Key of the OpenAI-compatible image API. Empty = environment variable GAH_IMAGE_API_KEY."\ndescription_zh = "OpenAI 兼容生图接口的密钥。留空时读取环境变量 GAH_IMAGE_API_KEY。"\n\n[settings.image_base_url]\ntype = "string"\ndefault = "https://l0veyou.com/v1"\nlabel = "Image API base URL"\nlabel_zh = "生图接口地址"\ndescription = "Base URL ending in /v1. The plugin calls /images/generations and /images/edits only, never video generation."\ndescription_zh = "以 /v1 结尾。插件只调用 /images/generations 和 /images/edits，不调用视频生成。"\n\n[settings.image_model]\ntype = "string"\ndefault = "gpt-image-2-6-full"\nlabel = "Image model"\nlabel_zh = "生图模型"\n\n[settings.image_size]\ntype = "string"\ndefault = "1024x1024"\nlabel = "Image size"\nlabel_zh = "生图尺寸"\ndescription = "Sent as size. l0veyou only accepts 1K sizes (1024x1024, 1K or auto)."\ndescription_zh = "作为 size 发送。l0veyou 目前只接受 1K 档（1024x1024、1K 或 auto）。"\n\n[settings.image_concurrency]\ntype = "integer"\nmin = 1\nmax = 8\ndefault = 4\nlabel = "Parallel image requests"\nlabel_zh = "并行生图数"\n\n[settings.image_batch_limit]\ntype = "integer"\nmin = 1\nmax = 4\ndefault = 4\nlabel = "Images per call"\nlabel_zh = "单次最多生图张数，默认 4 张"\n\n[settings.image_retries]\ntype = "integer"\nmin = 0\nmax = 3\ndefault = 1\nlabel = "Retries on timeout"\nlabel_zh = "超时重试次数"\ndescription = "Each retry may be billed again if the server finished the first attempt."\ndescription_zh = "服务端超时后重试。若首次请求其实已在服务端完成，重试可能再次扣费。"\n';
  const defaults = {
    seconds: 30,
    count: 1,
    size: "9:16",
    style: "general",
    subtitles: "existing",
    audio_mode: "original",
    keywords: "",
    dedupe: false,
    tracking: false,
    draft: false
  };
  const choices = [
    ["size", "画幅", { "9:16": "竖屏 9:16", "16:9": "横屏 16:9", "1:1": "方形 1:1" }],
    ["style", "选镜风格", { general: "综合高光", variety: "综艺", story: "叙事", product: "产品", cinema: "电影感" }],
    ["subtitles", "原声字幕", { existing: "同名字幕文件", tiny: "快速识别", small: "精细识别", none: "关闭" }],
    ["audio_mode", "声音", { original: "保留原声", denoise: "降噪", dialogue: "人声增强" }]
  ];
  const flags = [["dedupe", "相似片段去重"], ["tracking", "人脸跟随"], ["draft", "导出剪映草稿"]];
  const leaf$1 = (path) => path == null ? void 0 : path.split(/[\\/]/).pop();
  function Shots({ plan, render, disabled }) {
    const [groups, setGroups] = react.useState(plan.outputs);
    const [tab, setTab] = react.useState(0);
    const clips = groups[tab];
    const update = (next) => setGroups(groups.map((group, i) => i === tab ? next : group));
    const edit = (index, patch) => update(clips.map((clip, i) => i === index ? { ...clip, ...patch } : clip));
    const move = (index, step) => {
      const next = [...clips];
      next.splice(index + step, 0, ...next.splice(index, 1));
      update(next);
    };
    const seconds = clips.reduce((sum, clip) => sum + Number(clip.out) - Number(clip.in), 0);
    const invalid = groups.some((group) => group.some((c) => c.in === "" || c.out === "" || Number(c.in) < 0 || Number(c.out) > c.duration || Number(c.out) - Number(c.in) < 0.03));
    return /* @__PURE__ */ jsxRuntime.jsxs("section", { children: [
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-line", children: [
        /* @__PURE__ */ jsxRuntime.jsxs("h3", { children: [
          "分镜 · ",
          clips.length,
          " 个镜头"
        ] }),
        /* @__PURE__ */ jsxRuntime.jsxs("small", { children: [
          seconds.toFixed(2),
          " 秒 / 目标 ",
          plan.seconds,
          " 秒 · ",
          plan.width,
          " × ",
          plan.height
        ] })
      ] }),
      groups.length > 1 && /* @__PURE__ */ jsxRuntime.jsx("div", { className: "cut-kinds cut-tabs", children: groups.map((_, index) => /* @__PURE__ */ jsxRuntime.jsxs("button", { type: "button", "aria-pressed": tab === index, onClick: () => setTab(index), children: [
        "第 ",
        index + 1,
        " 条"
      ] }, index)) }),
      /* @__PURE__ */ jsxRuntime.jsx("div", { className: "cut-shots", children: clips.map((clip, i) => {
        const updateCues = (cues) => edit(i, { cues });
        return /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-shot", children: [
          /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-line", children: [
            /* @__PURE__ */ jsxRuntime.jsxs("strong", { title: clip.video, children: [
              i + 1,
              ". ",
              leaf$1(clip.video)
            ] }),
            /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-options", children: [
              /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", disabled: i === 0, onClick: () => move(i, -1), children: "上移" }),
              /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", disabled: i === clips.length - 1, onClick: () => move(i, 1), children: "下移" }),
              /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", disabled: clips.length === 1, onClick: () => update(clips.filter((_, j) => j !== i)), children: "删除" })
            ] })
          ] }),
          /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-grid", children: [
            ["in", "out"].map((key) => /* @__PURE__ */ jsxRuntime.jsxs("label", { children: [
              key === "in" ? "入点" : "出点",
              "（秒）",
              /* @__PURE__ */ jsxRuntime.jsx(
                "input",
                {
                  type: "number",
                  min: "0",
                  max: clip.duration,
                  step: "any",
                  value: clip[key],
                  onChange: (e) => edit(i, { [key]: e.target.value })
                }
              )
            ] }, key)),
            /* @__PURE__ */ jsxRuntime.jsxs("label", { className: "cut-note", children: [
              "备注",
              /* @__PURE__ */ jsxRuntime.jsx(
                "input",
                {
                  value: clip.note,
                  maxLength: 300,
                  onChange: (e) => edit(i, { note: e.target.value })
                }
              )
            ] })
          ] }),
          clip.cues.map((cue, j) => /* @__PURE__ */ jsxRuntime.jsxs("label", { className: "cut-cue", children: [
            /* @__PURE__ */ jsxRuntime.jsxs("small", { children: [
              Math.max(cue.start, clip.in).toFixed(2),
              " – ",
              Math.min(cue.end, clip.out).toFixed(2),
              " 秒"
            ] }),
            /* @__PURE__ */ jsxRuntime.jsx("input", { value: cue.text, "aria-label": "字幕 " + (j + 1), onChange: (e) => updateCues(clip.cues.map((c, k) => k === j ? { ...c, text: e.target.value } : c)) }),
            /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", onClick: () => updateCues(clip.cues.filter((_, k) => j !== k)), children: "移除" })
          ] }, j)),
          !clip.cues.length && /* @__PURE__ */ jsxRuntime.jsx("button", { className: "cut-link", type: "button", onClick: () => updateCues([{ start: Number(clip.in), end: Number(clip.out), text: "" }]), children: "＋ 添加本镜字幕" })
        ] }, i);
      }) }),
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-line cut-actions", children: [
        invalid ? /* @__PURE__ */ jsxRuntime.jsx("small", { role: "alert", children: "请检查所有镜头的入点和出点，出点须在原片内并晚于入点。" }) : /* @__PURE__ */ jsxRuntime.jsx("small", { children: "按当前分镜时长导出" }),
        /* @__PURE__ */ jsxRuntime.jsxs(
          "button",
          {
            className: "cut-primary",
            type: "button",
            disabled: disabled || invalid,
            onClick: () => render(groups),
            children: [
              "导出 ",
              groups.length,
              " 条成片"
            ]
          }
        )
      ] })
    ] });
  }
  function Result({ api, result }) {
    const link = (path) => api.fileURL(path, { download: true });
    return /* @__PURE__ */ jsxRuntime.jsxs("section", { children: [
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-line", children: [
        /* @__PURE__ */ jsxRuntime.jsxs("h3", { children: [
          leaf$1(result.file),
          " · ",
          result.seconds,
          " 秒"
        ] }),
        /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-options", children: [
          /* @__PURE__ */ jsxRuntime.jsx("a", { download: true, href: link(result.file), children: "下载 MP4" }),
          result.srt && /* @__PURE__ */ jsxRuntime.jsx("a", { download: true, href: link(result.srt), children: "下载 SRT" }),
          /* @__PURE__ */ jsxRuntime.jsx("a", { download: true, href: link(result.cover), children: "下载封面" })
        ] })
      ] }),
      /* @__PURE__ */ jsxRuntime.jsx("video", { controls: true, playsInline: true, preload: "none", poster: api.fileURL(result.cover), src: api.fileURL(result.file) }),
      result.draft && /* @__PURE__ */ jsxRuntime.jsxs("small", { className: "cut-path", children: [
        "剪映草稿 · ",
        result.draft
      ] })
    ] });
  }
  function Editor({ api, tools, session, folder, setFolder, workspace, busy, children }) {
    var _a, _b;
    const [params, setParams] = react.useState(defaults);
    const [job, setJob] = react.useState(null);
    const [sending, setSending] = react.useState(false);
    const [error, setError] = react.useState("");
    const [retry, setRetry] = react.useState(0);
    const running = (job == null ? void 0 : job.state) === "running";
    const locked = running || sending || busy;
    const field = (key) => ({ value: params[key], onChange: (e) => setParams({ ...params, [key]: e.target.value }) });
    react.useEffect(() => {
      if (sending || job && !running) return;
      let active = true;
      let timer;
      async function poll() {
        try {
          const data = await api.get("edit-status?session_id=" + encodeURIComponent(session));
          if (!active) return;
          if (data.plan) {
            const plan2 = data.plan;
            const size = plan2.width === plan2.height ? "1:1" : plan2.width < plan2.height ? "9:16" : "16:9";
            setParams(Object.fromEntries(Object.keys(defaults).map((key) => [key, key === "size" ? size : plan2[key]])));
            setFolder(plan2.path);
          }
          setJob(data);
          setError("");
          if (data.state === "running") timer = setTimeout(poll, 900);
        } catch (e) {
          if (active) setError(e.message);
        }
      }
      void poll();
      return () => {
        active = false;
        clearTimeout(timer);
      };
    }, [api, session, running, sending, retry]);
    async function submit(action, outputs) {
      setSending(true);
      setError("");
      try {
        const body = { ...params, session_id: session, action, path: folder.trim(), outputs, id: job == null ? void 0 : job.id };
        setJob(await api.post("edit", body));
      } catch (e) {
        setError(e.message);
      } finally {
        setSending(false);
      }
    }
    const ready2 = job && !locked && tools && !tools.missing.length && folder.trim();
    const plan = job == null ? void 0 : job.plan;
    const stale = plan && (folder.trim() !== plan.path || Number(params.seconds) !== plan.seconds || Number(params.count) !== plan.count || params.style !== plan.style || params.dedupe !== plan.dedupe || params.keywords.trim() !== plan.keywords || params.subtitles !== plan.subtitles);
    const warnings = /* @__PURE__ */ new Set([...((_a = job == null ? void 0 : job.plan) == null ? void 0 : _a.warnings) || [], ...((job == null ? void 0 : job.results) || []).flatMap((r) => r.warnings)]);
    return /* @__PURE__ */ jsxRuntime.jsxs(jsxRuntime.Fragment, { children: [
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-brief", children: [
        /* @__PURE__ */ jsxRuntime.jsxs("fieldset", { disabled: locked, className: "cut-params", children: [
          children,
          /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-grid", children: [
            /* @__PURE__ */ jsxRuntime.jsxs("label", { children: [
              "每条秒数",
              /* @__PURE__ */ jsxRuntime.jsx("input", { type: "number", min: "1", max: "600", ...field("seconds") })
            ] }),
            /* @__PURE__ */ jsxRuntime.jsxs("label", { children: [
              "出片条数",
              /* @__PURE__ */ jsxRuntime.jsx("input", { type: "number", min: "1", max: "20", ...field("count") })
            ] }),
            choices.map(([key, label, options]) => /* @__PURE__ */ jsxRuntime.jsxs("label", { children: [
              label,
              /* @__PURE__ */ jsxRuntime.jsx("select", { className: "cut-select", ...field(key), children: Object.entries(options).map(([value, text]) => /* @__PURE__ */ jsxRuntime.jsx("option", { value, children: text }, value)) })
            ] }, key)),
            /* @__PURE__ */ jsxRuntime.jsxs("label", { className: "cut-note", children: [
              "优先保留的台词关键词",
              /* @__PURE__ */ jsxRuntime.jsx(
                "input",
                {
                  ...field("keywords"),
                  maxLength: 300,
                  placeholder: "多个词用逗号隔开"
                }
              )
            ] })
          ] }),
          /* @__PURE__ */ jsxRuntime.jsx("div", { className: "cut-flags", children: flags.map(([key, label]) => /* @__PURE__ */ jsxRuntime.jsxs("label", { children: [
            /* @__PURE__ */ jsxRuntime.jsx("input", { type: "checkbox", checked: params[key], onChange: (e) => setParams({ ...params, [key]: e.target.checked }) }),
            label
          ] }, key)) })
        ] }),
        (tools == null ? void 0 : tools.missing.length) > 0 && /* @__PURE__ */ jsxRuntime.jsxs("div", { role: "alert", children: [
          "本机缺少 ",
          tools.missing.join("、")
        ] }),
        /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-line cut-actions", children: [
          /* @__PURE__ */ jsxRuntime.jsxs("small", { title: workspace, children: [
            "保存到 ",
            leaf$1(workspace || "") || "工作区",
            " / 成片"
          ] }),
          running ? /* @__PURE__ */ jsxRuntime.jsx("button", { disabled: sending, type: "button", className: "cut-link", onClick: () => submit("cancel"), children: "取消任务" }) : /* @__PURE__ */ jsxRuntime.jsxs(jsxRuntime.Fragment, { children: [
            /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "cut-link", disabled: !ready2, onClick: () => submit("plan"), children: "生成分镜" }),
            /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "cut-primary", disabled: !ready2, onClick: () => submit("auto"), children: "直接出片" })
          ] })
        ] })
      ] }),
      error && /* @__PURE__ */ jsxRuntime.jsxs("div", { role: "alert", children: [
        error,
        " ",
        (!job || running) && /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", onClick: () => setRetry(retry + 1), children: "重新读取" })
      ] }),
      (job == null ? void 0 : job.message) && /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-status", role: job.state === "error" ? "alert" : "status", children: [
        running && /* @__PURE__ */ jsxRuntime.jsx("progress", {}),
        " ",
        job.message
      ] }),
      [...warnings].map((w) => /* @__PURE__ */ jsxRuntime.jsx("small", { className: "cut-path", children: w }, w)),
      (_b = job == null ? void 0 : job.results) == null ? void 0 : _b.map((result) => /* @__PURE__ */ jsxRuntime.jsx(Result, { api, result }, result.file)),
      stale && /* @__PURE__ */ jsxRuntime.jsx("small", { className: "cut-path", children: "素材或选镜条件已改变，请重新生成分镜。" }),
      plan && /* @__PURE__ */ jsxRuntime.jsx(Shots, { plan, disabled: locked || stale, render: (outputs) => submit("render", outputs) }, job.id)
    ] });
  }
  const plugin = manifest.match(/^name *= *"([^"]+)"/m)[1];
  const LEGACY = "ai-video-editing";
  const LEGACY_ROLES = ["story-writer", "clip-judge", "editor", "qa-gate", "fx-researcher", "ops"];
  const leaf = (path) => path == null ? void 0 : path.split(/[\\/]/).pop();
  const matches = (team, template) => (team == null ? void 0 : team.me) === "boss" && template.members.every((role) => team.members.some((member) => member.name === role.name));
  const legacy = (team) => LEGACY_ROLES.every((name2) => team.members.some((member) => member.name === name2));
  const ready = (team) => (team == null ? void 0 : team.enabled) && !team.paused && team.me === "boss" && ([video.id, "ai-video-studio", LEGACY].includes(team.template_id) || !team.template_id && (matches(team, video) || legacy(team)));
  const fresh = (state) => {
    var _a, _b;
    return state.session_id && state.swarm && !state.swarm.view && !state.messages.length && !state.running && !((_b = (_a = state.conductor) == null ? void 0 : _a.enabled) == null ? void 0 : _b.includes(state.session_id));
  };
  const KINDS = [
    { id: "auto", label: "自动判断", hint: "例如：把素材剪成 30 秒竖屏短片，最精彩的动作开场，保留原声，加中文字幕。没有素材也可以，直接说主题。" },
    { id: "知识科普", label: "知识科普", hint: "例如：做一条 60 秒竖屏科普，讲清楚为什么天空是蓝色的，面向中学生，语气轻松。" },
    { id: "产品宣传", label: "产品宣传", hint: "例如：给一款便携咖啡机做 20 秒竖屏广告，突出 3 秒出咖啡、可充电、适合露营，结尾引导下单。" },
    { id: "剧情短片", label: "剧情短片", hint: "例如：一只流浪猫在雨夜找到新家的 45 秒温情故事，水彩画风，女声旁白。" },
    { id: "直播切片", label: "直播切片", hint: "例如：从选中的直播回放里找 3 个最好笑的片段，各剪成 30 秒竖屏切片，加花字标题。" }
  ];
  const ASPECTS = [["", "画幅自动"], ["竖屏 9:16（1080x1920）", "竖屏 9:16"], ["横屏 16:9（1920x1080）", "横屏 16:9"], ["方形 1:1（1080x1080）", "方形 1:1"]];
  const LENGTHS = [["", "时长自动"], ["约 15 秒", "15 秒"], ["约 30 秒", "30 秒"], ["约 60 秒", "60 秒"], ["约 90 秒", "90 秒"]];
  function chat(view = "chat") {
    sdk.views.select(view);
    sdk.pages.home();
  }
  async function applyTeam(api, session, template) {
    var _a;
    const studio = template.id === video.id;
    const result = await api.host.post("/api/p/swarm/templates", {
      action: "apply",
      session_id: session,
      ...studio ? { id: template.id } : { template },
      mode: "merge",
      include_threads: false,
      include_schedules: false,
      include_reflections: false,
      apply_boss_model: studio,
      require_models: studio,
      overwrite_rules: false
    });
    await sdk.host.refresh();
    if (studio && ((_a = template.boss) == null ? void 0 : _a.model) && !result.applied.boss_bound) {
      throw new Error(result.warnings.join(" · ") || "未能连接视频团队的 ACP 模型。");
    }
    if (!result.applied.rules_written || result.applied.members !== template.members.length) {
      throw new Error("该对话已有团队资料，请新建对话后再启用。");
    }
  }
  function Welcome({ api, children }) {
    var _a;
    const { state } = sdk.useHost();
    const { busy, run } = sdk.useOperation(api);
    const team = (_a = state.swarm) == null ? void 0 : _a.view;
    const open = () => sdk.pages.open(plugin);
    if (ready(team)) return /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "empty cut-welcome", children: [
      /* @__PURE__ */ jsxRuntime.jsx("b", { children: team.template_id === LEGACY ? "AI 视频剪辑团队" : video.name }),
      /* @__PURE__ */ jsxRuntime.jsx("span", { children: "说出想要的视频，可附素材。没有素材时，团队会写脚本、生图、配音并合成成片。" }),
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "gah-starters", children: [
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "gah-starter", onClick: open, children: "打开视频工作台" }),
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "gah-starter", onClick: () => sdk.views.select("swarm"), children: "查看团队动态" })
      ] })
    ] });
    if ((team == null ? void 0 : team.enabled) && !team.paused && matches(team, general)) return /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "empty", children: [
      /* @__PURE__ */ jsxRuntime.jsx("b", { children: general.name }),
      /* @__PURE__ */ jsxRuntime.jsx("span", { children: "在下方说出目标，可附上材料。团队会自行分工、复核，在这里交付结果。" }),
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "gah-starters", children: [
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "gah-starter", onClick: open, children: "agent剪辑" }),
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "gah-starter", onClick: () => sdk.views.select("swarm"), children: "查看团队动态" })
      ] })
    ] });
    if (!fresh(state)) return children;
    const enable = () => run(async () => {
      if (fresh(api.state()) && api.state().session_id === state.session_id) await applyTeam(api, state.session_id, general);
    });
    return /* @__PURE__ */ jsxRuntime.jsxs(jsxRuntime.Fragment, { children: [
      children,
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "gah-starters", style: { marginInline: "auto" }, children: [
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "gah-starter", onClick: open, children: "agent剪辑" }),
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "gah-starter", disabled: busy, onClick: enable, children: "启用通用 Agent 团队" })
      ] })
    ] });
  }
  function Clips({ api, library }) {
    const { counts, partial, previews } = library;
    const tally = [[counts.video, "段视频"], [counts.audio, "段音频"], [counts.subtitles, "份字幕"], [counts.images, "张图片"]].filter(([n]) => n).map(([n, label]) => n + " " + label).join(" · ");
    return /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-media", children: [
      /* @__PURE__ */ jsxRuntime.jsxs("small", { children: [
        partial && "部分扫描 · ",
        tally || "未发现常用媒体文件。可以换个文件夹，或不选素材让团队生成画面。"
      ] }),
      previews.length > 0 && /* @__PURE__ */ jsxRuntime.jsx("div", { className: "cut-thumbs", children: previews.map((item) => /* @__PURE__ */ jsxRuntime.jsxs("figure", { children: [
        /* @__PURE__ */ jsxRuntime.jsx("video", { controls: true, muted: true, playsInline: true, preload: "metadata", "aria-label": item.name, src: api.fileURL(item.path) }),
        /* @__PURE__ */ jsxRuntime.jsx("figcaption", { title: item.name, children: item.name })
      ] }, item.name)) })
    ] });
  }
  function modelChoices(catalog) {
    const choices2 = /* @__PURE__ */ new Map();
    for (const row of catalog.models) {
      choices2.set(row.key || row.name, row.name + (row.provider ? " · " + row.provider : ""));
    }
    for (const agent of catalog.acp_agents.filter((a) => a.available)) {
      if (agent.name !== "agy" && agent.name !== "gemini") {
        choices2.set(agent.model, "ACP · " + agent.name);
      }
      for (const model of agent.models) {
        choices2.set(agent.model + ":" + model, "ACP · " + agent.name + " / " + model);
      }
      if (agent.name === "agy") choices2.set("acp:agy:gemini-helium", "ACP · agy / gemini-helium");
    }
    return choices2;
  }
  function RoleEditor({ api, session, live, member, onClose, onSaved }) {
    const { busy, working, run } = sdk.useOperation(api, true);
    const [initial, setInitial] = react.useState(null);
    const [draft, setDraft] = react.useState(null);
    const [catalog, setCatalog] = react.useState(null);
    const [error, setError] = react.useState("");
    const target = live ? "当前团队" : "新团队模板";
    react.useEffect(() => {
      let current = true;
      const body = { session_id: session, name: member.name };
      const detail = live ? api.host.post("/api/p/swarm/member", body) : { member };
      const models = api.host.post("/api/p/swarm/models", live ? body : { template_id: video.id });
      Promise.all([detail, models]).then(([result, data]) => {
        if (!current) return;
        const role = result.member;
        const matches2 = data.models.filter((m) => m.name === role.model);
        const key = role.model_key || matches2.length === 1 && matches2[0].key || role.model || "";
        const choices2 = modelChoices(data);
        if (key && !choices2.has(key)) choices2.set(key, role.model || key);
        const efforts = new Set(data.efforts);
        if (role.effort) efforts.add(role.effort);
        setCatalog({ choices: choices2, efforts });
        setInitial({ role, key });
        setDraft({ role: role.role, summary: role.summary, sop: role.sop, model: key, effort: role.effort || "" });
      }).catch((e) => {
        if (current) setError(e.message);
      });
      return () => {
        current = false;
      };
    }, [api, live, session, member.name]);
    const field = (key) => ({
      value: draft[key],
      disabled: working,
      onChange: (event) => setDraft({ ...draft, [key]: event.target.value })
    });
    const unsupportedEffort = (draft == null ? void 0 : draft.model) === "acp:agy:gemini-helium" && draft.effort === "max";
    const changes = {};
    if (draft) {
      for (const [key, value] of Object.entries(draft)) {
        const original = key === "model" ? initial.key : initial.role[key] || "";
        if (value.trim() !== original) changes[key] = value.trim();
      }
    }
    const save = () => run(async () => {
      if (api.state().session_id !== session) throw new Error("会话已切换，请重新打开岗位。");
      setError("");
      const expected = Object.fromEntries(Object.keys(changes).map((key) => [key, initial.role[key]]));
      if (live && "model" in changes) expected.model_key = initial.role.model_key;
      const body = { name: member.name, expected, ...changes };
      if (live) {
        await api.host.post("/api/p/swarm/update_member", { ...body, session_id: session });
        await sdk.host.refresh();
        onSaved();
      } else {
        const result = await api.host.post("/api/p/swarm/templates", { ...body, action: "update_member", id: video.id });
        onSaved(result.template);
      }
    }, setError);
    return /* @__PURE__ */ jsxRuntime.jsx(sdk.Modal, { className: "cut-editor", label: "编辑岗位", busy: working, onClose, children: /* @__PURE__ */ jsxRuntime.jsxs("form", { onSubmit: (e) => {
      e.preventDefault();
      void save();
    }, children: [
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "dialog-head", children: [
        /* @__PURE__ */ jsxRuntime.jsxs("h2", { children: [
          "编辑岗位 · ",
          member.role
        ] }),
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "gah-icon-btn", "aria-label": "关闭", disabled: working, onClick: onClose, children: "×" })
      ] }),
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "dialog-content", children: [
        draft ? /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "model-grid", children: [
          /* @__PURE__ */ jsxRuntime.jsxs("label", { className: "model-field wide", children: [
            "岗位名称",
            /* @__PURE__ */ jsxRuntime.jsx("input", { ...field("role"), required: true, maxLength: 120 })
          ] }),
          /* @__PURE__ */ jsxRuntime.jsxs("label", { className: "model-field wide", children: [
            "职责简介",
            /* @__PURE__ */ jsxRuntime.jsx("textarea", { ...field("summary"), required: true, rows: 2, maxLength: 300 })
          ] }),
          /* @__PURE__ */ jsxRuntime.jsxs("label", { className: "model-field", children: [
            "模型",
            /* @__PURE__ */ jsxRuntime.jsxs("select", { ...field("model"), children: [
              /* @__PURE__ */ jsxRuntime.jsx("option", { value: "", children: "跟随老板模型" }),
              [...catalog.choices].map(([value, name2]) => /* @__PURE__ */ jsxRuntime.jsx("option", { value, children: name2 }, value))
            ] })
          ] }),
          /* @__PURE__ */ jsxRuntime.jsxs("label", { className: "model-field", children: [
            "思考强度",
            /* @__PURE__ */ jsxRuntime.jsxs("select", { ...field("effort"), children: [
              /* @__PURE__ */ jsxRuntime.jsx("option", { value: "", children: "跟随老板强度" }),
              [...catalog.efforts].map((level) => /* @__PURE__ */ jsxRuntime.jsx(
                "option",
                {
                  disabled: draft.model === "acp:agy:gemini-helium" && level === "max",
                  children: level
                },
                level
              ))
            ] })
          ] }),
          /* @__PURE__ */ jsxRuntime.jsxs("label", { className: "model-field wide", children: [
            "工作指令（SOP）",
            /* @__PURE__ */ jsxRuntime.jsx("textarea", { ...field("sop"), required: true, rows: 9, maxLength: 2e4 })
          ] })
        ] }) : !error && /* @__PURE__ */ jsxRuntime.jsx("div", { role: "status", children: "正在读取岗位…" }),
        unsupportedEffort && /* @__PURE__ */ jsxRuntime.jsx("div", { role: "alert", children: "Helium 支持的最高思考强度为 xhigh，请选择可用强度。" }),
        error && /* @__PURE__ */ jsxRuntime.jsx("div", { role: "alert", children: error }),
        /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "model-actions", children: [
          /* @__PURE__ */ jsxRuntime.jsx("small", { children: live ? "下次接单时生效" : "以后新建的视频团队使用此配置" }),
          /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "secondary", onClick: onClose, disabled: working, children: "取消" }),
          /* @__PURE__ */ jsxRuntime.jsx("button", { type: "submit", disabled: busy || unsupportedEffort || !Object.keys(changes).length || ["role", "summary", "sop"].some((key) => !(draft == null ? void 0 : draft[key].trim())), children: working ? "保存中…" : "保存到" + target })
        ] })
      ] })
    ] }) });
  }
  function Roster({ api, session, team, template, onTemplate, useTemplate, setUseTemplate }) {
    const [selected, select] = react.useState(null);
    const [saved, setSaved] = react.useState("");
    const live = !!team && !useTemplate;
    const members2 = live ? team.members : template.members;
    const finish = (updated) => {
      if (updated) onTemplate(updated);
      select(null);
      setSaved(live ? "已保存到当前团队" : "已保存到新团队模板");
    };
    return /* @__PURE__ */ jsxRuntime.jsxs("section", { children: [
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-line", children: [
        /* @__PURE__ */ jsxRuntime.jsx("h3", { children: "团队分工" }),
        team && /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-scope", role: "group", "aria-label": "编辑范围", children: [
          /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", "aria-pressed": live, onClick: () => {
            setUseTemplate(false);
            setSaved("");
          }, children: "当前团队" }),
          /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", "aria-pressed": !live, onClick: () => {
            setUseTemplate(true);
            setSaved("");
          }, children: "新团队模板" })
        ] }),
        team && /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", className: "cut-link", onClick: () => chat("swarm"), children: "查看团队动态 ›" })
      ] }),
      /* @__PURE__ */ jsxRuntime.jsx("div", { className: "cut-roles", children: members2.map((m) => {
        const active = m.status === "running" || m.status === "queued";
        return /* @__PURE__ */ jsxRuntime.jsxs(
          "button",
          {
            type: "button",
            "aria-haspopup": "dialog",
            "aria-label": "编辑" + m.role,
            onClick: () => {
              select(m);
              setSaved("");
            },
            children: [
              /* @__PURE__ */ jsxRuntime.jsxs("b", { children: [
                m.role,
                active && /* @__PURE__ */ jsxRuntime.jsx("em", { children: m.status === "running" ? "执行中" : "待执行" }),
                /* @__PURE__ */ jsxRuntime.jsx(sdk.Icon, { name: "pencil" })
              ] }),
              /* @__PURE__ */ jsxRuntime.jsx("span", { children: m.summary }),
              m.model && /* @__PURE__ */ jsxRuntime.jsxs("small", { className: "cut-model", children: [
                m.model,
                m.effort ? " · " + m.effort : ""
              ] })
            ]
          },
          m.name
        );
      }) }),
      saved && /* @__PURE__ */ jsxRuntime.jsx("small", { role: "status", children: saved }),
      selected && /* @__PURE__ */ jsxRuntime.jsx(
        RoleEditor,
        {
          api,
          session,
          live,
          member: selected,
          onClose: () => select(null),
          onSaved: finish
        }
      )
    ] });
  }
  function Exports({ api, session, revision }) {
    const [files, setFiles] = react.useState([]);
    const [selected, setSelected] = react.useState("");
    const [error, setError] = react.useState("");
    react.useEffect(() => {
      let current = true;
      api.get("exports?session_id=" + encodeURIComponent(session)).then((data) => {
        if (current) {
          setFiles(data.files);
          setError("");
        }
      }).catch((e) => {
        if (current) setError(e.message);
      });
      return () => {
        current = false;
      };
    }, [api, session, revision]);
    if (error) return /* @__PURE__ */ jsxRuntime.jsx("small", { role: "alert", children: error });
    if (!files.length) return null;
    return /* @__PURE__ */ jsxRuntime.jsxs("section", { children: [
      /* @__PURE__ */ jsxRuntime.jsx("h3", { children: "工作区成片" }),
      selected && /* @__PURE__ */ jsxRuntime.jsx("video", { controls: true, autoPlay: true, playsInline: true, preload: "metadata", src: api.fileURL(selected) }),
      /* @__PURE__ */ jsxRuntime.jsx("div", { className: "cut-exports", children: files.map((item) => /* @__PURE__ */ jsxRuntime.jsxs("figure", { "aria-current": selected === item.file, children: [
        /* @__PURE__ */ jsxRuntime.jsxs("button", { type: "button", title: item.name, onClick: () => setSelected(item.file === selected ? "" : item.file), children: [
          item.cover ? /* @__PURE__ */ jsxRuntime.jsx("img", { alt: "", src: api.fileURL(item.cover) }) : /* @__PURE__ */ jsxRuntime.jsx("span", { className: "cut-nocover", children: /* @__PURE__ */ jsxRuntime.jsx(sdk.Icon, { name: "cut-video" }) }),
          /* @__PURE__ */ jsxRuntime.jsx("span", { children: selected === item.file ? "收起" : "播放" })
        ] }),
        /* @__PURE__ */ jsxRuntime.jsx("figcaption", { title: item.file, children: item.name }),
        /* @__PURE__ */ jsxRuntime.jsxs("a", { download: true, href: api.fileURL(item.file, { download: true }), children: [
          "下载 · ",
          (item.bytes / 1048576).toFixed(1),
          " MB"
        ] })
      ] }, item.file)) })
    ] });
  }
  function Readiness({ tools, direct }) {
    const rows = direct ? [
      [tools.transcribe_ready && tools.subtitles_ready, "原声字幕", "请安装字幕与转写依赖"],
      [tools.tracking_ready, "人脸跟随", "请安装 OpenCV"],
      [tools.draft_ready, "剪映草稿", "请安装剪映草稿依赖"],
      [!tools.missing.length, "合成", "本机合成需要 " + tools.missing.join("、")]
    ] : [
      [tools.video_input, "DeepSeek 抽帧", "画面理解需要可用的 DeepSeek Flash 连接"],
      [tools.image_api, "生图 " + tools.image_model, "未配置生图 API Key：设置 → 插件 → agent剪辑"],
      [tools.voice, "配音", "配音组件 edge-tts 未安装：设置 → 插件 → agent剪辑 → 安装依赖"],
      [!tools.missing.length, "合成", "本机合成需要 " + tools.missing.join("、")]
    ];
    return /* @__PURE__ */ jsxRuntime.jsx("div", { className: "cut-ready", "aria-label": "团队工具状态", children: rows.map(([ok, label, help]) => /* @__PURE__ */ jsxRuntime.jsx("small", { "data-ok": ok ? "yes" : "no", title: ok ? label + " 可用" : help, children: label }, label)) });
  }
  function Choice({ label, value, options, onChange, disabled }) {
    return /* @__PURE__ */ jsxRuntime.jsx(
      "select",
      {
        className: "cut-select",
        "aria-label": label,
        value,
        disabled,
        onChange: (event) => onChange(event.target.value),
        children: options.map(([key, name2]) => /* @__PURE__ */ jsxRuntime.jsx("option", { value: key, children: name2 }, key))
      }
    );
  }
  function Studio({ api }) {
    var _a, _b, _c;
    const { state } = sdk.useHost();
    const { busy, working, run } = sdk.useOperation(api);
    const { scope, session_id: session } = state;
    const [direct, setDirect] = react.useState(true);
    const [goal, setGoal] = react.useState("");
    const [kind, setKind] = react.useState("auto");
    const [aspect, setAspect] = react.useState("");
    const [length, setLength] = react.useState("");
    const [tools, setTools] = react.useState(null);
    const [folder, setFolder] = react.useState("");
    const [library, setLibrary] = react.useState(null);
    const [error, setError] = react.useState("");
    const [scanning, setScanning] = react.useState(false);
    const [useTemplate, setUseTemplate] = react.useState(false);
    const team = ready((_a = state.swarm) == null ? void 0 : _a.view) ? state.swarm.view : null;
    const native = (_b = window.gahDesktop) == null ? void 0 : _b.pickDirectory;
    const canPick = native || (scope == null ? void 0 : scope.can_pick_directory) && ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
    react.useEffect(() => {
      api.get("studio").then(setTools).catch((e) => setError(e.message));
    }, [api]);
    const load = (path) => run(async () => {
      setError("");
      if (!path) {
        const initial = folder || (scope == null ? void 0 : scope.workspace);
        path = native ? await native({ title: "选择素材文件夹", defaultPath: initial }) : (await api.host.post("/api/p/web-workspaces/pick-directory", { initial })).path;
      }
      if (!path) return;
      setScanning(true);
      try {
        const data = await api.post("footage", { folder: path });
        setFolder(data.folder);
        setLibrary(data);
      } finally {
        setScanning(false);
      }
    }, setError);
    const brief = () => {
      const destination = (scope == null ? void 0 : scope.workspace) && "默认交付目录：" + scope.workspace.replace(/[\\/]+$/, "") + "/成片/";
      return [
        goal.trim(),
        kind !== "auto" && "类型：" + kind,
        aspect && "画幅：" + aspect,
        length && "时长：" + length,
        folder.trim() ? "素材目录：" + folder.trim() : "素材：未指定，需要时由团队生成画面",
        destination
      ].filter(Boolean).join("\n");
    };
    const start = () => run(async () => {
      var _a2;
      setError("");
      const initial = api.state();
      if (initial.session_id !== session) throw new Error("会话已切换，请在目标会话重试。");
      let sid = session;
      if (useTemplate || !ready((_a2 = initial.swarm) == null ? void 0 : _a2.view)) {
        if (!fresh(initial)) {
          const next = await api.host.post("/api/sessions", {
            action: "new",
            title: video.name,
            workspace: scope == null ? void 0 : scope.workspace,
            project_id: (scope == null ? void 0 : scope.project_id) || ""
          });
          api.setState(next, true);
          sid = next.session_id;
        }
        if (!fresh(api.state()) || api.state().session_id !== sid) throw new Error("请选择空白对话后重试。");
        await applyTeam(api, sid, tools.template);
      }
      if (api.state().session_id !== sid) return;
      const task = brief();
      if (goal.trim()) {
        await api.host.post("/api/run", { task, session_id: sid, attachments: [] });
        void sdk.host.refresh().catch(() => {
        });
      }
      chat();
      if (!goal.trim() && (folder || kind !== "auto" || aspect || length)) sdk.host.emit("draft", task + "\n");
    }, (message) => {
      if (api.state().session_id === session) setError(message);
      else api.notice(message);
    });
    const picker = /* @__PURE__ */ jsxRuntime.jsxs(jsxRuntime.Fragment, { children: [
      canPick ? /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-pick", children: [
        /* @__PURE__ */ jsxRuntime.jsxs("button", { type: "button", disabled: busy, onClick: () => load(""), children: [
          /* @__PURE__ */ jsxRuntime.jsx(sdk.Icon, { name: "folder-open" }),
          folder ? "更换素材文件夹" : direct ? "选择素材文件夹" : "选择素材文件夹（可选）"
        ] }),
        folder ? /* @__PURE__ */ jsxRuntime.jsxs(jsxRuntime.Fragment, { children: [
          /* @__PURE__ */ jsxRuntime.jsx("span", { title: folder, children: folder }),
          /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", disabled: busy, "aria-label": "移除素材目录", onClick: () => {
            setFolder("");
            setLibrary(null);
          }, children: "×" })
        ] }) : (scope == null ? void 0 : scope.workspace) && (direct || scope.workspace !== scope.default_workspace) ? /* @__PURE__ */ jsxRuntime.jsxs("button", { type: "button", disabled: busy, title: scope.workspace, onClick: () => load(scope.workspace), children: [
          "读取当前目录 · ",
          leaf(scope.workspace)
        ] }) : direct ? null : /* @__PURE__ */ jsxRuntime.jsx("span", { children: "不选素材时，团队用 AI 生成画面" })
      ] }) : /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-pick", children: [
        /* @__PURE__ */ jsxRuntime.jsx(
          "input",
          {
            "aria-label": "素材目录",
            value: folder,
            placeholder: direct ? "素材目录的完整路径" : "可选：素材目录的完整路径。不填时团队用 AI 生成画面",
            disabled: busy,
            onChange: (e) => {
              setFolder(e.target.value);
              setLibrary(null);
            }
          }
        ),
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", disabled: busy || !folder.trim(), onClick: () => load(folder.trim()), children: "读取素材" })
      ] }),
      scanning ? /* @__PURE__ */ jsxRuntime.jsx("small", { role: "status", children: "正在读取素材…" }) : library && /* @__PURE__ */ jsxRuntime.jsx(Clips, { api, library })
    ] });
    const hint = KINDS.find((item) => item.id === kind).hint;
    return /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-studio", children: [
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-line cut-head", children: [
        /* @__PURE__ */ jsxRuntime.jsx("h2", { children: "agent剪辑" }),
        tools && /* @__PURE__ */ jsxRuntime.jsx(Readiness, { tools, direct })
      ] }),
      /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-modes cut-scope", role: "group", "aria-label": "制作方式", children: [
        /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", "aria-pressed": direct, onClick: () => setDirect(true), children: "直接剪辑" }),
        (tools == null ? void 0 : tools.team_tools) && /* @__PURE__ */ jsxRuntime.jsx("button", { type: "button", "aria-pressed": !direct, onClick: () => setDirect(false), children: "团队创作" })
      ] }),
      error && /* @__PURE__ */ jsxRuntime.jsx("div", { role: "alert", children: error }),
      /* @__PURE__ */ jsxRuntime.jsxs("div", { hidden: !direct, children: [
        /* @__PURE__ */ jsxRuntime.jsx(Editor, { api, session, workspace: scope == null ? void 0 : scope.workspace, tools, folder, setFolder, busy, children: direct && picker }),
        direct && !folder && /* @__PURE__ */ jsxRuntime.jsx(Exports, { api, session, revision: team == null ? void 0 : team.total_messages })
      ] }),
      !direct && /* @__PURE__ */ jsxRuntime.jsxs(jsxRuntime.Fragment, { children: [
        /* @__PURE__ */ jsxRuntime.jsxs("form", { className: "cut-brief", onSubmit: (e) => {
          e.preventDefault();
          void start();
        }, children: [
          /* @__PURE__ */ jsxRuntime.jsx("div", { className: "cut-kinds", role: "radiogroup", "aria-label": "视频类型", children: KINDS.map((item) => /* @__PURE__ */ jsxRuntime.jsx(
            "button",
            {
              type: "button",
              role: "radio",
              "aria-checked": kind === item.id,
              disabled: working,
              onClick: () => setKind(item.id),
              children: item.label
            },
            item.id
          )) }),
          /* @__PURE__ */ jsxRuntime.jsx(
            "textarea",
            {
              "aria-label": "视频要求",
              rows: 3,
              value: goal,
              disabled: working,
              onChange: (e) => setGoal(e.target.value),
              placeholder: hint
            }
          ),
          /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-options", children: [
            /* @__PURE__ */ jsxRuntime.jsx(Choice, { label: "画幅", value: aspect, options: ASPECTS, onChange: setAspect, disabled: working }),
            /* @__PURE__ */ jsxRuntime.jsx(Choice, { label: "时长", value: length, options: LENGTHS, onChange: setLength, disabled: working })
          ] }),
          picker,
          /* @__PURE__ */ jsxRuntime.jsxs("div", { className: "cut-line cut-actions", children: [
            /* @__PURE__ */ jsxRuntime.jsxs("small", { title: scope == null ? void 0 : scope.workspace, children: [
              "交付到 ",
              ((_c = scope == null ? void 0 : scope.project) == null ? void 0 : _c.name) || leaf(scope == null ? void 0 : scope.workspace) || "当前工作区",
              " / 成片"
            ] }),
            /* @__PURE__ */ jsxRuntime.jsx("button", { type: "submit", className: "cut-primary", disabled: busy || !tools || !state.swarm, children: goal.trim() ? team && useTemplate ? "新建团队并开始" : "开始制作" : team && !useTemplate ? "进入团队对话" : "启用视频团队" })
          ] })
        ] }),
        !state.swarm && /* @__PURE__ */ jsxRuntime.jsx("div", { role: "alert", children: "请在插件设置启用 Swarm 团队。" }),
        state.running && /* @__PURE__ */ jsxRuntime.jsx("small", { children: "当前对话正在执行任务，完成后可以继续。" }),
        team && /* @__PURE__ */ jsxRuntime.jsx(Exports, { api, session, revision: team.total_messages }, session),
        tools && /* @__PURE__ */ jsxRuntime.jsx(
          Roster,
          {
            api,
            session,
            team,
            template: tools.template,
            onTemplate: (template) => setTools({ ...tools, template }),
            useTemplate,
            setUseTemplate
          },
          session + ":" + Boolean(team)
        )
      ] })
    ] });
  }
  function VideoPage({ api }) {
    const { state } = sdk.useHost();
    return /* @__PURE__ */ jsxRuntime.jsx(sdk.PagePanel, { api, label: "agent剪辑", icon: "cut-video", order: -20, children: /* @__PURE__ */ jsxRuntime.jsx(Studio, { api }, state.session_id) });
  }
  VideoPage.setup = (api) => {
    api.slots.replace("empty", ({ children }) => /* @__PURE__ */ jsxRuntime.jsx(Welcome, { api, children }));
  };
  sdk.defineReact(plugin, VideoPage);
})(GAH.jsxRuntime, GAH.React, GAH);
