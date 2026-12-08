# 观鸟手记

观鸟手记是一个在浏览器里运行的中文观鸟智能体，适合计划一次观鸟、辨认遇见的鸟，以及保存观鸟日志。你可以和助手聊观鸟经历，也可以请它联网查观鸟点、比较天气和查询路线。

## 启动网页

在 GitHub 仓库点 **Code → Download ZIP**，解压后用 VS Code 打开包含 `birding_web.py` 的文件夹。项目在 Windows 和 Python 3.11 上验证过。第一次启动需要联网安装依赖。

在 VS Code 的 Windows PowerShell 终端运行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m streamlit run birding_web.py --server.address 127.0.0.1 --server.port 8502 --theme.base light --theme.primaryColor "#386047"
```

如果使用 Windows 上的 Git Bash，可以运行：

```bash
py -3.11 -m venv .venv
./.venv/Scripts/python.exe -m pip install -r requirements.txt
./.venv/Scripts/python.exe -m streamlit run birding_web.py --server.address 127.0.0.1 --server.port 8502 --theme.base light --theme.primaryColor "#386047"
```

以后启动时，只需运行对应代码块的最后一行。浏览器通常会自动打开，也可以手动访问 [本机观鸟助手](http://127.0.0.1:8502)。使用时保持终端开启；退出可按 Ctrl+C。

## 配置模型

在网页左侧「模型设置」选「课堂代理」或「OpenAI 官方」，填入对应的 API Key，点击「应用设置」。聊天、联网规划、文字辨鸟和 AI 整理日志需要模型 Key。手写与查看本地日志、照片辨认的本机候选对照可直接使用。

查询具体路线需要另外在「路线设置 · 高德地图」填写高德 **Web 服务** Key。未填写时，仍可从回答打开高德查看目的地，再在地图里输入出发地。[高德开放平台](https://console.amap.com/)

## 使用示例

| 页面 | 可以怎么用 | 助手会做什么 |
| --- | --- | --- |
| 观鸟计划 | 「我在北京，12 月想观鸟，帮我找几个公开点位和有记录的鸟种。」 | 联网查找公开观鸟点和季节鸟种，附参考来源。给出具体日期和时段后，可用 Open-Meteo 比较降水概率和风速。 |
| 追问路线 | 「从北京南站坐地铁去第一个点，怎么走？」 | 只有在追问时才查路线。地点不明确时先请你确认。配置地图 Key 后，可查看路线步骤、距离和预计耗时。 |
| 文字辨鸟 | 在「辨认鸟类」填「北京玉渊潭」和月份，输入「一只黑色水鸟，嘴和额头都是白色」。 | 北京观测优先用本地文字索引查特征。线索不足或地点在北京以外时联网补查。多个候选相似时，可以补充特征继续比较。 |
| 照片辨鸟 | 打开「用照片辨认常见鸭类」，上传清晰的 JPG、PNG 或 WebP，点「识别照片」。 | 本机提取照片向量并对照参考图，给出候选。勾选「把照片候选用于下面的对话」后，可以用地点、月份和描述进一步区分。 |
| 观鸟日志 | 手写正文并附照片，或选择一段对话后点「生成日志草稿」。 | AI 生成可编辑的纯文本。你确认后再保存。已保存的日志可随时查看或删除。 |

「观鸟计划」也能直接聊天。例如输入「我今天没有看到预想中的鸟，好难过」，助手会先回应这段经历。

## 人和 Agent 如何配合

- **计划行程**　你给出城市、月份和偏好。助手查公开点位和季节记录，你选好目的地后，再决定是否补查天气和路线。
- **辨认鸟类**　你提供亲眼看到的特征。助手给出相似种和有助区分的细节，你再补充线索或保留待确认。可选的 GBIF MCP 用于补查公开观测记录。
- **整理记录**　你选择对话或旧日志作为素材。助手整理草稿，你确认观察日期、地点和鸟名后再保存。

## 数据、模型与使用范围

- 北京本地检索（RAG）包含从官方名录整理的 527 条鸟名和居留信息，以及 38 种鸟的特征资料摘要。中文 BGE 模型在本机计算向量。参考照片通过链接查看。[北京市野生鸟类名录](https://yllhj.beijing.gov.cn/ztxx/ysdw/ml/202504/t20250422_4071634.shtml) · [Wild Beijing 中文指南](https://wildbeijing.org/birders-guide-to-beijing/a-guide-to-beijings-common-birds/) · [BGE 模型](https://huggingface.co/BAAI/bge-small-zh-v1.5) · [ONNX 转换版](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/75c43b0)
- 照片辨认原型覆盖绿头鸭、斑嘴鸭、绿翅鸭、赤膀鸭、赤麻鸭、鸳鸯、凤头潜鸭和普通秋沙鸭。库外鸟种或模糊远景可能误判。参考向量的原图出处与许可记录在 `duck_references.json`，两套本地模型的许可文件随模型目录提供。[DINOv2-small](https://huggingface.co/facebook/dinov2-small)
- 天气评级覆盖目的地当地当天到未来第 6 天。超出范围时仍可获取观鸟点和季节鸟种，天气临近出发再查。[Open-Meteo](https://open-meteo.com/en/docs) · [GBIF MCP](https://github.com/cyanheads/gbif-biodiversity-mcp-server)
- 日志正文和附图保存在运行目录的 `观鸟日志.sqlite3`。照片辨认在本机完成，启用对话比较时发送的是候选文字。用 AI 整理时，选中的对话或日志正文会发给你配置的模型服务。

## 项目文件

| 文件 | 用途 |
| --- | --- |
| `birding_web.py`、`birding_web.css` | 网页入口和界面样式 |
| 其余 `.py` 文件 | 对话、天气、路线、辨鸟、照片来源、GBIF 查询和本地日志 |
| `beijing_*.json`、`beijing_vectors.npz` | 北京鸟种名录、特征摘要和文字向量索引 |
| `duck_*.json`、`duck_vectors.npz` | 鸭类候选、参考图来源和照片向量索引 |
| `embedding_model/`、`duck_vision_model/` | 本地模型、分词文件和许可证，保留原有目录 |
| `requirements.txt` | 安装依赖 |
