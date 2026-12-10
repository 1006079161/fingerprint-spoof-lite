# fingerprint-spoof-lite · 轻量版浏览器指纹伪装

> 用本地 Chrome 内核 + CDP（Chrome DevTools Protocol）做的多环境 / 指纹伪装工作台。
> 每个环境独立 Profile、独立调试端口、独立代理、一整套内部自洽的指纹参数。
> 不用下载 Chromium 源码、不用编译，本机装了 Chrome 就能跑。

**不修改 Chromium 源码** —— 能走浏览器原生层的绝不写 JS 注入。
这是本项目和「纯 JS 注入脚本」最大的区别，也是它更稳的原因。

```
┌──────────────────────────────────────────────────────────┐
│  Web 管理台 (Flask)  /  本地 REST API                     │
│  环境 CRUD · 启动/停止 · 一键体检 · 代理探测               │
└───────────────┬──────────────────────────────────────────┘
                │ subprocess
┌───────────────▼──────────────────────────────────────────┐
│  Chrome 进程（每环境一个）                                │
│  --user-data-dir (隔离) --remote-debugging-port (独立)     │
│  --proxy-server · --force-webrtc-ip-handling-policy       │
└───────────────┬──────────────────────────────────────────┘
                │ CDP (WebSocket)
┌───────────────▼──────────────────────────────────────────┐
│  ① 原生层 Emulation（无 hook 痕迹，Blink/C++ 生效）        │
│     timezone · locale · UA + Client Hints · screen/DPR    │
│     geolocation · 权限授予                                │
│  ② 注入层（只在原生层覆盖不到的地方补）                    │
│     Canvas · Audio · WebGL 参数族 · 字体枚举 · WebGPU     │
│  ③ 子上下文（Worker / OOPIF iframe 同套参数）              │
└──────────────────────────────────────────────────────────┘
```

---

## 一、它解决什么问题

同一台电脑上开多个账号，平台看到的是**同一台机器**：同样的 UA、同样的 Canvas、
同样的显卡、同样的时区。本工具让每个环境在这些维度上都是「另一台机器」，
并且——这一点最关键——**这台「机器」自己的各项参数必须互相说得通**。

风控不是查单个值，而是做多维交叉一致性打分：

| 矛盾 | 后果 |
|---|---|
| UA 说 macOS，WebGL 报 NVIDIA D3D11 | 直接高风险 |
| 时区 Asia/Shanghai，出口 IP 在德国 | 直接高风险 |
| 屏幕 2560×1600，视口只有 957×401 | 直接高风险 |
| 主线程 CPU 12 核，Worker 里 16 核 | 直接高风险 |

所以本项目的设计主线是**自洽（consistency）**，而不是「能改多少个参数」。
`core/audit.py` 就是为此存在的：它把页面里真实读到的值拉回来，和配置逐项比对。

---

## 二、为什么用 CDP 而不是「一堆 JS 注入」

我们实测过纯注入路线，踩了 6 个坑，每一个都是这个层次的**结构性缺陷**，不是代码写错了：

| 坑 | 本质 |
|---|---|
| 只有首个页面生效 | `Page.addScriptToEvaluateOnNewDocument` 绑在 CDP 会话上，会话断即失效 |
| Worker 里读到真实显卡 | Worker 是独立 JS 全局，主线程补丁物理上进不去 |
| 跨进程 iframe 读到真实值 | OOPIF 需要单独 attach，顶层注入管不到 |
| Canvas 两次读数不一致 | 累积噪声会漂移，反而比不伪装更可疑 |
| 伪造 getter `toString` 露馅 | 原生是 `get hardwareConcurrency`，匿名函数一眼看穿 |
| 命令发了没生效 | CDP 命令必须等响应，否则被丢弃 |

本项目对应的做法：

1. **能给原生就给原生**。时区、语言、UA、Client Hints、screen/DPR、地理位置
   全部走 `Emulation.*`，数值由 Blink 直接给出，`toString()` 天然 native。
2. **注入只补剩下的 5 个维度**（Canvas/Audio/WebGL/字体/WebGPU），
   且统一用弱引用表登记「原生签名」，让 `toString()` 回来的仍是 `[native code]`。
3. **子上下文同参数下发**：`Target.setAutoAttach` 对 Worker / OOPIF iframe 注入同一套前缀。
4. **幂等**：Canvas/Audio 的噪声是「基于原始快照 + 确定性哈希」，不是累积相加。
   同一环境重启 100 次，指纹值也一样（种子由环境 ID 做 MD5 得到，不用 `hash()`）。

---

## 三、功能

| 能力 | 实现 |
|---|---|
| 环境隔离 | 每环境独立 `--user-data-dir`，Cookie/缓存/IndexedDB/Service Worker 全隔离 |
| 独立调试端口 | `--remote-debugging-port`，可直接被 Selenium / Playwright / Puppeteer 接管 |
| 代理 | `--proxy-server`（http/https/socks5），并支持探测出口 IP |
| IP ↔ 指纹自动对齐 | 探测到 IP 归属后自动改时区/语言/经纬度，杜绝地理矛盾 |
| 原生指纹覆盖 | UA、UA-CH、platform、语言、时区、screen、DPR、geolocation |
| WebGL | vendor/renderer + 纹理/视口/点尺寸上限 + 精度格式（按显卡档次成套） |
| Canvas | 幂等像素噪声（可复现，不漂移） |
| Audio | `AudioBuffer.getChannelData` 出口噪声（检测走的是 OfflineAudioContext） |
| 字体枚举 | `FontFaceSet.check` + `queryLocalFonts` 按平台白名单回答 |
| WebGPU | `adapter.info` 与 WebGL renderer 指向同一块显卡 |
| Worker / iframe | 自动附加，主线程与子上下文参数一致 |
| WebRTC | 强制走代理，禁非代理 UDP，防空口 IP 泄漏 |
| 环境体检 | 读回真实值，逐项期望 vs 实际，给一致性得分 |
| 随机指纹 | 按「设备基线」成套生成（Win/Mac × 多显卡 × 多时区），天然自洽 |

---

## 四、快速开始（Windows）

前提：已安装 Chrome 或 Edge，Python 3.10+。

```bash
pip install -r requirements.txt
python app.py
```

浏览器打开 <http://127.0.0.1:5000>：

1. 「＋ 新建环境」→ 填名字
2. 点「🎲 随机一套自洽指纹」（或手填）
3. 需要代理就填 `http://ip:port` / `socks5://ip:port`，勾选「按 IP 自动匹配时区语言」
4. 创建 → 启动 → 点「体检」

`run.bat` 是一键启动脚本（可改成你自己的 Python 路径）。

---

## 五、API

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/profiles` | 环境列表（含运行状态） |
| POST | `/api/profiles` | 新建。`{"name","random":true,"proxy","match_proxy":true}` |
| PUT | `/api/profiles/<id>` | 修改 |
| DELETE | `/api/profiles/<id>` | 删除（运行中会先停） |
| POST | `/api/profiles/<id>/start` | 启动，返回 `pid` / `port` |
| POST | `/api/profiles/<id>/stop` | 停止 |
| GET | `/api/profiles/<id>/audit` | 环境体检（期望 vs 实际） |
| POST | `/api/proxy/check` | 探测出口 IP / 时区 / 建议语言 |
| GET | `/api/random` | 生成一套随机自洽指纹 |
| GET | `/api/browser` | 本机浏览器路径 |

体检返回示例（实测，19 项全过）：

```json
{
  "score": 100.0, "passed": 19, "total": 19,
  "checks": [
    {"item": "CPU 核数", "expected": "10", "actual": "10", "ok": true},
    {"item": "WebGL 渲染器",
     "expected": "ANGLE (Apple, Apple M2, Metal)",
     "actual":   "ANGLE (Apple, Apple M2, Metal)", "ok": true},
    {"item": "视口/屏幕比例合理", "expected": "0.40 ~ 1.00", "actual": "0.75", "ok": true}
  ]
}
```

---

## 六、目录结构

```
.
├── app.py                  # Flask 管理台 + REST API
├── run.bat                 # 一键启动
├── core/
│   ├── models.py           # Profile 模型 + JSON 持久化
│   ├── fingerprint.py      # 指纹生成 / Chrome 参数 / stealth JS / WebGL 参数表
│   ├── cdp.py              # CDP 会话、原生 Emulation、Worker/iframe 自动附加
│   ├── launcher.py         # 进程启停与状态同步
│   ├── audit.py            # 环境体检（期望 vs 实际）
│   └── proxycheck.py       # 代理探测 + IP → 时区/语言映射
├── templates/index.html    # 管理界面
├── tools/site_probe.py     # 公共检测站探针（排障用）
└── tests/                  # 纯函数级单元测试，不需要浏览器
```

---

## 七、测试

```bash
python -m unittest discover -s tests -v
```

28 个用例，覆盖：种子确定性、随机指纹自洽性、UA-CH 版本跟随、WebGL 分档、
字体白名单、注入脚本合法性、体检判定能否识别真实泄漏（CPU/Canvas/字体/几何）。

---

## 八、已知限制（请务必读完再评估）

这是一个**参数级 / CDP 级**方案，不是内核级。诚实的天花板：

- 对普通检测站（browserleaks 等）能过；对 **Google / Facebook 级别**的风控，
  JS 层 hook 仍可能被识别（creepjs 实测仍有 `stealth` 比例不为 0）。
- **TLS/JA3 指纹**改不了 —— 那是握手包特征，只有改 BoringSSL 才能变。
- 首次导航前有极短窗口期（注入 → 导航的时序），本方案已用「空白页先注入再导航」规避。
- 未做：WebRTC 内网 IP 精细化、CSS 媒体查询、JS 计时器抖动、行为层伪装。

要继续往上抬，只有两条路：接入**已打补丁的内核**（如 Camoufox / 授权定制 Chromium），
或自建 Chromium fork（长期 1–2 人维护，每 4–6 周跟进一个 stable）。

---

## 九、合规声明

本项目是**环境隔离与效率工具**，不是「防封号神器」。

合法用途：跨境电商多店铺运营、社媒矩阵管理、广告 A/B 测试、联盟营销、
数据采集与市场调研、品牌保护、前端兼容性测试。

禁止用途：虚假账号注册、刷量欺诈、规避平台审核、冒充他人身份、任何违法活动。
使用者须保证**主体信息真实**，并自行承担所在平台规则与当地法律的责任。

---

## License

MIT
