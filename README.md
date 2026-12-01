# 自媒体运营工作台（AI 博主版）

面向抖音 + 小红书、不露脸口播的 AI 博主：**采集 → 筛选 → 拆解 → 评论洞察 → 选题 → 文案 → 克隆声音配音 → 自动出片**，全流程在本地跑。

```
浏览器插件（你正常刷抖音/小红书）──► 本地工作台（FastAPI + SQLite）
                                        ├─ 作品筛选：爆款系数 / 收藏比 / 评论比
                                        ├─ 对标账号管理
                                        ├─ 评论检索 + AI 评论洞察 ──► 选题库
                                        ├─ AI 爆款拆解 ─────────────► 选题库
                                        ├─ AI 联网检索热点 ─────────► 选题库
                                        ├─ AI 口播文案（+ 小红书图文版）
                                        ├─ 我的声音：浏览器录音 → 阿里云 CosyVoice 复刻
                                        └─ 视频流水线：你的音色配音 + 自然停顿 → 字幕 → 9:16 + 3:4 成片 + SRT
```

## 0. 部署到腾讯云服务器（推荐：随时随地用浏览器打开）

适用于：腾讯云轻量应用服务器 · Ubuntu 22.04 / 24.04 · 已备案的域名。

**准备**
1. 域名解析：在 DNSPod（或你的域名服务商）添加 A 记录，例如 `studio.你的域名.com` → 服务器公网 IP
2. 防火墙：腾讯云控制台 → 轻量服务器 → 防火墙，确认放行 **80** 和 **443** 端口
3. 准备两个 Key：
   - DeepSeek API Key：在 [DeepSeek 开放平台](https://platform.deepseek.com) 创建（AI 功能用，需要充值少量余额）
   - 阿里云百炼 API Key：在 [百炼控制台](https://bailian.console.aliyun.com) 创建（配音用，可以以后再填）

**部署（约 5~10 分钟）**
腾讯云控制台 → 轻量服务器 → 点「登录」打开网页终端，粘贴运行：

```bash
curl -fsSL https://raw.githubusercontent.com/carlosxiaoqing/self-media-operations/claude/inspiring-ramanujan-206gwg/deploy/install.sh | sudo bash
```

按提示填写域名、邮箱、登录密码和两个 Key（Key 和密码输入时不显示，只保存在你的服务器上）。完成后会显示工作台地址和浏览器插件口令。

如果服务器连不上 GitHub（国内偶尔出现），脚本会提示你在电脑上下载代码 zip、用网页终端的「上传文件」传到服务器后重试。

**日常管理**（在网页终端里运行）

| 命令 | 作用 |
|---|---|
| `smo status` / `smo logs` | 查看运行状态 / 日志 |
| `smo update` | 更新到最新代码（配置保留，提示时直接回车） |
| `smo env` | 修改配置（如补填阿里云 Key），保存后自动重启 |
| `smo check` | 检查 DeepSeek 的 JSON 输出、联网搜索、看图能力是否可用 |
| `smo cert` | 重新申请 HTTPS 证书（解析或防火墙改好后） |

**服务器版和本地版的区别**
- AI 使用 **DeepSeek**（Claude 不支持中国内地）。写文案、拆解、评论分析正常可用；热点检索需要 DeepSeek 联网搜索能力，按句配画面会优先让模型看素材缩略图。这两项若当前模型不支持，会自动降级（热点检索提示不可用，配画面改为根据素材说明匹配），运行 `smo check` 可以看到具体情况
- 必须登录才能访问；浏览器采集插件在弹窗里填写工作台地址和口令即可连接
- 数据保存在服务器的 `/var/lib/smo`，代码在 `/opt/smo`

## 1. 安装运行

工作台运行在**你自己的电脑上**，浏览器打开 http://127.0.0.1:8000 使用。需要准备：

| 软件 | Windows | macOS |
|---|---|---|
| Python 3.11+ | [python.org](https://www.python.org/downloads/) 下载安装，勾选 *Add Python to PATH* | `brew install python` |
| ffmpeg | `winget install Gyan.FFmpeg` | `brew install ffmpeg` |
| Claude Code（AI 功能） | 见下方「接入 Claude」 | 同左 |

然后：

- **Windows**：双击 `scripts\start.bat`
- **macOS**：终端运行 `bash scripts/start.sh`

第一次运行会自动安装依赖并生成 `.env` 配置文件（用记事本/文本编辑器打开填写）。启动后打开 http://127.0.0.1:8000 ，先在首页填写「我的账号定位」，AI 的所有产出都会参考它。

### 公网访问（Cloudflare Tunnel）

想在手机上、或者不在电脑前时也能用，可以用 Cloudflare Tunnel 给工作台接一个公网地址。工作台仍然跑在你电脑上（Claude 订阅、视频合成都在本机），Cloudflare 只负责把外网访问转进来，免费。

**前提**：电脑要开着、工作台要在运行。

**第 1 步：设置访问密码（必须）**
在 `.env` 里填写 `SMO_PASSWORD=你的密码`，重启工作台。通过公网访问时要先输密码；没设密码时公网访问会被直接拒绝，避免别人用你的 Claude 订阅和阿里云额度。

**第 2 步：安装 cloudflared**
- Windows：`winget install Cloudflare.cloudflared`
- macOS：`brew install cloudflared`

**第 3 步：开启隧道**

先试用（不需要 Cloudflare 账号）：
- Windows：双击 `scripts\tunnel.bat`
- macOS：`bash scripts/tunnel.sh`

窗口里会出现 `https://xxxx.trycloudflare.com`，用手机打开、输入密码即可。这个地址**每次启动都会变**，只适合临时用。

长期使用（固定地址，需要一个托管在 Cloudflare 上的域名）：
```bash
cloudflared tunnel login                                  # 浏览器里授权你的 Cloudflare 账号
cloudflared tunnel create smo                             # 创建名为 smo 的隧道
cloudflared tunnel route dns smo studio.你的域名.com        # 绑定子域名
```
在 `~/.cloudflared/config.yml`（Windows 为 `%USERPROFILE%\.cloudflared\config.yml`）写入：
```yaml
tunnel: smo
credentials-file: <上一步 create 输出的 json 文件路径>
ingress:
  - hostname: studio.你的域名.com
    service: http://127.0.0.1:8000
  - service: http_status:404
```
之后运行 `scripts/tunnel.sh smo`（Windows：`scripts\tunnel.bat smo`），就能用 `https://studio.你的域名.com` 访问。

**更安全的做法（推荐）**：在 Cloudflare Zero Trust → Access 里给这个域名加一条规则，只允许你的邮箱登录（免费版支持 50 人）。这样别人连登录页都看不到，再加上工作台自己的密码，是两层保护。

**注意**：
- 通过公网上传素材，单次最多约 95MB（Cloudflare 免费版限制）。大文件请在电脑上直接打开 http://127.0.0.1:8000 上传
- AI 任务（拆解、评论分析、热点、写文案）都在后台执行，页面会自动刷新，不受 Cloudflare 100 秒超时影响
- 浏览器采集插件仍然连本机 http://127.0.0.1:8000，不经过公网
- 用 Claude 订阅登录的方式只适合你自己用；不要把地址和密码给别人用，否则需要改成 API Key（见下）

### 接入 Claude（用你的 Claude 订阅，不需要 API Key）

和 Codex CLI 用 ChatGPT 账号登录的方式一样，工作台默认通过本机的 **Claude Code** 调用 Claude：

1. 安装 Claude Code（见 https://code.claude.com/docs ），在终端运行一次 `claude`，按提示用你的 Claude 账号（Pro / Max）登录
2. 保持 `.env` 里 `SMO_AI_BACKEND=claude_code`（默认），启动工作台，首页会显示「AI 引擎：可用」

之后点「AI 拆解 / 分析评论区 / 检索热点 / 写文案」时，工作台会在后台运行 `claude -p`：结构化任务不开放任何工具，热点检索只开放联网搜索，用的是你订阅的额度。

说明：
- 这种方式只适合**你自己在本机使用**。如果以后把工作台提供给别人用，按 Anthropic 的规定需要改成 API Key：`SMO_AI_BACKEND=api` 并填写 `ANTHROPIC_API_KEY`
- 订阅有用量上限，短时间内大量调用可能会被限流，稍等一会儿再试即可
- 调用时会自动去掉环境里的 `ANTHROPIC_API_KEY`，避免 Claude Code 误用 API Key 按量计费

## 2. 数据采集：浏览器插件（不花钱、不写爬虫）

1. Chrome 打开 `chrome://extensions` → 开启「开发者模式」→「加载已解压的扩展程序」→ 选择 `extension/` 目录
2. 保持工作台运行，正常浏览抖音/小红书网页版：
   - 刷推荐流、搜索关键词 → 采集作品数据
   - 打开作品、**展开评论区并往下滚** → 采集评论（含展开的回复）
   - 进入作者主页 → 采集粉丝数（用于计算爆款系数）和作品列表
3. 插件图标上的数字是本次新采集的条数

**原理与边界**：插件只「旁听」页面自己已经加载的接口数据，不主动发请求、不翻页、不批量抓取，行为和你手动浏览一样，所以风险很低；代价是采集量取决于你浏览了多少。请只用于自己的选题研究，不要转售或公开他人数据。

解析逻辑在后端 `app/parsers/`（按数据「形状」识别作品/评论/账号，不依赖具体接口路径），平台改版时改 Python + 补测试即可，不用重装插件。也支持在「作品筛选」页导入 CSV（手动整理的表格）。

## 3. 热点：AI 联网检索

「热点」页输入检索方向，Claude 会用 web search 联网搜索最近的 AI 新品/新功能/热议事件，结合你的定位给出切入角度和时效建议，一键加入选题库。抖音/小红书站内热榜需要登录才能看，在浏览器里刷热榜相关作品，插件会采集，然后到「作品筛选」按发布时间排序查看。

## 4. 自动剪辑：用你的声音配音

### 输入 → 输出

| 输入 | 说明 |
|---|---|
| 声音样本（一次性） | 在「我的声音」页用浏览器直接录 10~20 秒，或上传 wav/mp3/m4a |
| 口播文案 | 整段粘贴自动断句；**空一行 = 换段落**（停得更久）；句中想停就加逗号 |
| 语速 / 停顿节奏 | 语速 0.9~1.2x；节奏：紧凑（快节奏短视频）/ 自然 / 舒缓（讲解类） |
| 画面素材（可选） | 录屏、视频或图片，自动循环并裁切填满；不传就用纯色底 + 大字幕 |
| 顶部标题、背景音乐（可选） | 标题常驻顶部；BGM 自动压低垫在人声下 |

输出：抖音 1080×1920 MP4、小红书 1080×1440 MP4、SRT 字幕、配音 WAV，以及分镜表（每个镜头的时间、文案、用了哪个素材、为什么）。

### 按句匹配画面（AI 分镜）

上传多段素材后：

1. 每段视频截 4 帧带时间戳的关键帧，拼成一张缩略图；
2. Claude 看缩略图 + 你写的说明，给每句文案挑最贴合的素材和起始秒数（讲到哪步就切到哪步的画面，开头钩子配最吸引人的画面）；
3. 按每句的实际时长截取画面并拼接：同一素材连着用时自动合并、不跳切；同一段视频被多次使用时自动往后取，避免重复画面；图片加缓慢推近效果；
4. 横屏录屏放进竖屏时完整显示在中间、背景模糊填充，不会被裁掉两边。

AI 不可用（没登录 Claude Code、或关闭了 AI 分镜）时，自动退回「按上传顺序平均分配」，照样出片。走 Claude Code 时只开放「读取缩略图文件夹」这一个权限。

### 声音复刻：阿里云百炼 CosyVoice（不需要显卡）

1. 打开 [阿里云百炼控制台](https://bailian.console.aliyun.com)，用阿里云账号登录并开通服务（需实名认证）
2. 在「API-KEY」页面创建 Key，填到 `.env` 的 `DASHSCOPE_API_KEY`，重启工作台
3. 还没录音也能先出片：系统默认使用阿里云预置音色「龙安洋」（青年男声）临时替代
4. 方便时打开「我的声音」页，照着页面上的稿子录 15 秒左右 → 提交复刻 → 约 1 分钟后可以试听
5. 复刻完成后自动切换成你的声音；不满意就多录几版对比，把最像的设为默认

系统会自动处理录音：转成 24kHz 单声道、去掉首尾静音、超过 20 秒自动截断，并检查音量过小/爆音。

### 「合理的停顿和语气」是怎么做的

- 配音按**整句**合成（不是一个字一个字拼），句子内部的语调、轻重由模型根据你的声音自然处理
- 每句合成后先裁掉首尾自带的静音，再按规则插入停顿：句号约 0.3 秒、问号/感叹号约 0.4 秒（给观众反应时间）、省略号 0.5 秒、换段 0.65 秒、开头钩子后多留半拍
- 「停顿节奏」整体缩放这些停顿（紧凑 ×0.6、舒缓 ×1.4）
- 逐句合成的时长直接作为字幕时间轴，字幕和声音严格对齐；字幕再拆成 ≤15 字的短行

### 费用

| 环节 | 是否花钱 |
|---|---|
| 剪辑合成（ffmpeg：字幕、画面、混音、导出） | 免费，在你电脑上跑 |
| 声音复刻 + 配音（阿里云百炼） | 按字数计费，60 秒视频约 240 字，几分钱以内；新用户通常有免费额度。以百炼控制台计费说明为准 |
| 占位音（先看画面效果） | 免费 |
| 「用我自己的整段录音」模式 | 免费（不调用任何云服务） |
| AI 写文案、拆解、评论洞察（Claude） | 默认走你的 Claude 订阅，不额外付费；改用 API Key 时按 token 计费 |

（可选）有 NVIDIA 显卡的话可以改用本地 GPT-SoVITS，完全免费：设置 `SMO_TTS_PROVIDER=gpt_sovits` 及 `.env.example` 里的相关项。

## 5. 合规提醒

- 按照《人工智能生成合成内容标识办法》（2025 年 9 月起施行），使用克隆声音/数字人的内容需要标识。系统会在克隆配音的视频右上角加上「AI合成声音」角标，**发布时也请勾选平台的「内容由 AI 生成」声明**。
- 只克隆**你本人**的声音。
- 评论数据只用于自己的选题研究。

## 6. 目录结构

```
app/
  main.py            路由与页面
  models.py          数据表（作品/评论/账号/选题/洞察/视频任务）
  parsers/           抖音、小红书接口 JSON 解析
  services/ai.py     Claude：爆款拆解、评论洞察、热点检索、口播文案
  services/metrics.py 爆款系数等指标与筛选
  services/ingest.py 入库去重、CSV 导入
  services/jobs.py   视频任务后台执行
  services/tasks.py  AI 任务后台执行（避免代理超时）
  auth.py            公网访问登录保护
  services/voices.py 录音样本预处理、复刻流程
  video/             配音(tts, cosyvoice)、字幕与停顿(subtitles)、ffmpeg 流水线(pipeline)
  templates/ static/ 页面
extension/           Chrome 采集插件（Manifest V3）
scripts/             一键启动、Cloudflare Tunnel 脚本（Windows .bat / macOS .sh）
tests/               测试（pytest）
```

## 7. 路线图

- [ ] 评论区自动「下一页」辅助（仍由人触发，控制频率）
- [ ] 自己账号的数据复盘（创作者后台导出 → 导入），对比选题效果
- [ ] 分镜可视化编辑（拖拽调整每句用哪个素材）后重新渲染
- [ ] 生成剪映草稿（pyJianYingDraft），直接在剪映里打开精修
- [ ] 数字人画面（蝉镜/HeyGen 等 API，或 MuseTalk / LatentSync 本地部署）
- [ ] 封面图自动生成、发布排期
