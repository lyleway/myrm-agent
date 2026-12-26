---
name: bilibili-content
description: >-
  Analyze Bilibili videos from their title and description, or from a transcript
  the user provides, summarizing content and identifying key insights. Optimized
  for Chinese video content research, competitive analysis, and knowledge
  extraction.
version: 1.0.0
category: media
tags:
  - bilibili
  - video
  - subtitle
  - content-analysis
  - media
  - chinese
allowed-tools: web_search_tool web_fetch_tool file_write_tool
contract:
  steps:
    - "Phase 1: Identify — locate the target Bilibili video(s) and extract metadata"
    - "Phase 2: Extract — read the video's title and description, or the transcript the user provides"
    - "Phase 3: Analyze — summarize, extract key points, and identify insights"
    - "Phase 4: Deliver — format findings per user's needs"
  potential_traps:
    - description: "Subtitle text unavailable (the framework does not read Bilibili subtitles; most need a login, AI-generated ones included)"
      mitigation: "Analyze the video description and title, ask the user for a transcript when the content depends on what is spoken, and tell the user the summary rests on the description and title, not on what is said in the video."
      severity: medium
    - description: "AI-generated subtitles may contain recognition errors"
      mitigation: "Cross-reference key terms; flag uncertain passages from context"
      severity: low
    - description: "Some videos are region-locked or require VIP"
      mitigation: "Inform user of access limitation; extract available metadata"
      severity: low
  success_criteria: "Accurate summary with key takeaways and timestamps for important sections"
  estimated_duration_seconds: 600
---

# Bilibili Content Analysis

## Overview

Bilibili (B站) is China's leading video platform with extensive knowledge, educational, and tech content. This skill analyzes a video from its title and description, or from a transcript the user provides, and turns it into structured, actionable notes.

## Phase 1: Identify Videos

### Finding Videos

Use `web_search_tool` with Bilibili-specific queries; `site:bilibili.com` keeps the results on Bilibili:
- `site:bilibili.com "topic"` — results from Bilibili only
- `site:bilibili.com "topic" 教程` — filtered by type
- BV number lookup: `BV1xx411c7xx` format

### Extract Video Metadata

From a Bilibili URL:
- **BV ID** — the unique video identifier (BV + 10 characters), read from the URL
- **Title** and **description** — read with `web_fetch_tool`; the description often carries the UP主's outline

## Phase 2: Extract Content

### Text Source

Use `web_fetch_tool` with the Bilibili video URL to read the title and description. The framework does not read Bilibili subtitles: most need a login, so the spoken content is usually out of reach. If the user pastes a transcript or provides a subtitle file, analyze that text instead.

### Without a Transcript

Fall back to:
1. Video description (UP主常在描述中放内容大纲)
2. Pinned comments or 置顶评论
3. Related articles on the same topic
4. Danmaku (弹幕) high-frequency keywords as topic indicators

## Phase 3: Analyze

### Summary Levels

Provide the appropriate depth based on user needs:

**Quick Summary (1-2 paragraphs)**
- Main thesis and conclusion
- 3-5 key takeaways

**Detailed Notes**
- Section-by-section breakdown with timestamps
- Key quotes and data points
- Tools, resources, or references mentioned

**Competitive Analysis**
- Compare claims across multiple videos on the same topic
- Identify consensus vs. controversial takes
- Note what each UP主 emphasizes or omits

### Analysis Template

```
## 视频分析: [Title]
UP主: [Name, if known] | 时长: [HH:MM:SS, if known] | BV号: [BVID]

### 摘要
[2-3 sentence overview]

### 关键要点
1. [Timestamp] — [Point]
2. [Timestamp] — [Point]
...

### 重要引述
- "[Direct quote]" — [Context]

### 提到的资源
- [Tool/link/book mentioned in the video]

### 批判性评估
- 优点: [What the video gets right]
- 不足: [What it misses or oversimplifies]
- 倾向: [Any commercial or ideological slant]
```

## Phase 4: Deliver

Format output based on use case:

| Use Case | Format |
|----------|--------|
| Quick reference | Bullet-point summary |
| Study notes | Detailed notes with timestamps |
| Content creation | Key insights + quotable moments |
| Research | Comparative analysis across videos |
| Learning path | Structured knowledge extraction |

### Multi-Video Analysis

When analyzing several videos on the same topic:
1. Create a comparison matrix
2. Identify points of agreement and disagreement
3. Rank videos by depth, accuracy, and production quality
4. Recommend the best starting point for the user
