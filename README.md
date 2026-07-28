# PulseForge Mania

PulseForge Mania 是一个完全本地运行的 osu!mania 自动制谱工具。它从音乐中提取节拍、强弱与起音，使用可复现的规则和 Pattern Grammar 生成 4K/7K 谱面，并导出可直接导入 osu! 的 `.osu` 或 `.osz`。

> 本工具生成的内容只面向个人练习和未排名谱面。[osu! 官方排名规则](https://osu.ppy.sh/wiki/en/Ranking_criteria)不允许用生成工具创建 Ranked 谱面的 timing 或 hit objects。

## 能做什么

- 导入 MP3、OGG、WAV、FLAC、M4A。
- 自动分析 BPM、拍号、offset、局部变速、强度段落和候选音符，并分别给出可信度。
- 分析运行在受监督的单独进程中；中断后可从已完成阶段继续。
- 用两小节重音试听选择拍号候选，用 onset 吸附、A/B 试听和 ±5–20ms 精调确认 offset；仍可手动添加变速 timing 锚点。
- 使用 1–20 难度曲线；4K 与 7K 分别校准平均/峰值负载，高难会按需自动解锁 1/24 与 1/32 局部细分。
- 分开控制混乱度、LN、Chord、Jack、细分和左右手负载。
- 使用独立的 4K 与 7K Pattern Pack，支持 Balanced、Readable、Stream、Chordstream、Jack、Chordjack、LN Flow、Tech、Hybrid 和 O2Jam 主技能，并可添加一个辅助技能。
- 以段落和四小节乐句分配密度；重复段落复用 Pattern 骨架后再镜像或变形。
- 同一配置生成最多三个确定性变体。
- 锁定满意段落，只对选区执行更难、更简单、更规整或更混乱的重生成。
- 查看平均/持续/峰值 NPS、目标负载、快速同轨重叠、Jack、Chord、LN、轨道分布和熵等质量指标。
- 导出 `.osu v14` 和包含音频及多个难度的 `.osz`。

导出实现遵循 osu! 官方的 [`.osu` 文件格式说明](https://osu.ppy.sh/wiki/en/Client/File_formats/osu_%28file_format%29)。

## 启动

环境要求：Windows 10/11、Python 3.12 或 3.13，以及 Node.js 20+（只在首次安装和前端重建时使用）。系统不需要另装 FFmpeg；音频转换使用 `imageio-ffmpeg` 自带的 Windows 二进制。

首次使用：

```powershell
.\setup.ps1
```

之后双击 `start.bat`。应用只监听 `127.0.0.1:8765`，不会把音频上传到网络。

如果机器上有 .NET 8 SDK，`setup.ps1` 还会构建固定版本的官方 osu!mania 解析/难度 sidecar；没有它也能完整生成和导出，只是质量报告中的官方星级会留空。当前工作区也支持放在 `.tools/dotnet/` 下的项目本地 SDK。

## 基本流程

1. 导入你有权使用的音乐，等待本地快速分析。
2. 比较半速/原速/双速 BPM；试听自动拍号候选的两小节重音，再对 Offset 自动方案做 A/B 试听，最后确认必要的变速锚点。
3. 选择 4K/7K、1–20 难度、混乱度、主/辅技能、LN 和 seed，生成 1–3 个变体。
4. 在波形框选小节，局部执行更简单、更难、更规整、更混乱或 LN 调整；满意部分可锁定。
5. 单独导出 `.osu`，或勾选多个难度后导出含音频的 `.osz`。

修改 timing 会让旧谱面立即失效，以防旧时间戳被误导出；保存后请重新生成。

## 开发

后端：

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --reload --port 8765
```

前端：

```powershell
cd frontend
npm run dev
```

测试：

```powershell
.\.venv\Scripts\python.exe -m pytest
cd frontend
npm run build
```

## 项目数据

项目保存在 `data/projects/<project-id>/`，包括：

- `manifest.json`：项目与音频元数据。
- `analysis.json`：与难度无关的音乐分析缓存。
- `analysis-checkpoints/*.npz`：可校验、可中断续跑的 decode / HPSS / onset / beat 阶段缓存。
- `charts/*.json`：谱面、配置、锁定区间和质量报告。
- canonical audio：最终导出和分析使用的同一份音频。

删除项目目录即可移除本地数据。请只使用你有权处理和游玩的音频。
