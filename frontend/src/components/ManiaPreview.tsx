import { LockKeyhole, MousePointer2 } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import type {
  Chart,
  ChartNote,
  Section,
  SelectionRange,
} from "../types";
import { formatTime } from "../utils";

interface ManiaPreviewProps {
  chart: Chart;
  bpm: number;
  currentTimeMs: number;
  durationMs: number;
  selection: SelectionRange | null;
  sections: Section[];
}

const LANE_COLORS = [
  "#d7ff4f",
  "#71d7ff",
  "#a98cff",
  "#ff77b7",
  "#ffae57",
  "#63e6be",
  "#f3f6e9",
];

const KEY_BINDINGS: Record<4 | 7, { code: string; label: string }[]> = {
  4: [
    { code: "KeyD", label: "D" },
    { code: "KeyF", label: "F" },
    { code: "KeyJ", label: "J" },
    { code: "KeyK", label: "K" },
  ],
  7: [
    { code: "KeyS", label: "S" },
    { code: "KeyD", label: "D" },
    { code: "KeyF", label: "F" },
    { code: "Space", label: "—" },
    { code: "KeyJ", label: "J" },
    { code: "KeyK", label: "K" },
    { code: "KeyL", label: "L" },
  ],
};

function noteVisible(note: ChartNote, from: number, to: number): boolean {
  const end = note.end_time_ms ?? note.time_ms;
  return end >= from && note.time_ms <= to;
}

export function ManiaPreview({
  chart,
  bpm,
  currentTimeMs,
  durationMs,
  selection,
  sections,
}: ManiaPreviewProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const currentTimeRef = useRef(currentTimeMs);
  const judgementTimerRef = useRef<number | null>(null);
  const [canvasSize, setCanvasSize] = useState({ width: 0, height: 0 });
  const [pressedLanes, setPressedLanes] = useState<number[]>([]);
  const [judgement, setJudgement] = useState<string | null>(null);
  const keys = chart.profile.keys;
  const bindings = KEY_BINDINGS[keys];

  useEffect(() => {
    currentTimeRef.current =
      currentTimeMs > 0
        ? currentTimeMs
        : selection?.startMs ?? chart.notes[0]?.time_ms ?? 0;
  }, [chart.notes, currentTimeMs, selection?.startMs]);

  const visibleNotes = useMemo(() => {
    const anchor =
      currentTimeMs > 0
        ? currentTimeMs
        : selection?.startMs ?? chart.notes[0]?.time_ms ?? 0;
    return chart.notes.filter((note) =>
      noteVisible(note, Math.max(0, anchor - 900), anchor + 6_500),
    );
  }, [chart.notes, currentTimeMs, selection?.startMs]);

  useEffect(() => {
    const host = hostRef.current;
    const canvas = canvasRef.current;
    if (!host || !canvas) return;

    const resize = () => {
      const rect = host.getBoundingClientRect();
      const ratio = Math.min(window.devicePixelRatio || 1, 2);
      const width = Math.max(320, rect.width);
      const height = Math.max(420, rect.height);
      canvas.width = Math.round(width * ratio);
      canvas.height = Math.round(height * ratio);
      canvas.style.width = `${width}px`;
      canvas.style.height = `${height}px`;
      const context = canvas.getContext("2d");
      context?.setTransform(ratio, 0, 0, ratio, 0, 0);
      setCanvasSize((current) =>
        current.width === width && current.height === height
          ? current
          : { width, height },
      );
    };

    resize();
    const observer = new ResizeObserver(resize);
    observer.observe(host);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    const inputIsFocused = (target: EventTarget | null) => {
      const element = target instanceof HTMLElement ? target : null;
      return Boolean(
        element?.closest("input, select, textarea, [contenteditable='true']"),
      );
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (inputIsFocused(event.target)) return;
      const lane = bindings.findIndex((binding) => binding.code === event.code);
      if (lane < 0) return;
      event.preventDefault();
      if (event.repeat) return;
      setPressedLanes((pressed) =>
        pressed.includes(lane) ? pressed : [...pressed, lane],
      );

      const now = currentTimeRef.current;
      let nearestDelta = Number.POSITIVE_INFINITY;
      for (const note of chart.notes) {
        if (note.lane !== lane) continue;
        const delta = Math.abs(note.time_ms - now);
        if (delta < nearestDelta) nearestDelta = delta;
      }
      const nextJudgement =
        nearestDelta <= 45
          ? "PERFECT"
          : nearestDelta <= 90
            ? "GREAT"
            : nearestDelta <= 145
              ? "GOOD"
              : "MISS";
      setJudgement(nextJudgement);
      if (judgementTimerRef.current != null) {
        window.clearTimeout(judgementTimerRef.current);
      }
      judgementTimerRef.current = window.setTimeout(
        () => setJudgement(null),
        420,
      );
    };

    const handleKeyUp = (event: KeyboardEvent) => {
      const lane = bindings.findIndex((binding) => binding.code === event.code);
      if (lane < 0) return;
      setPressedLanes((pressed) => pressed.filter((value) => value !== lane));
    };

    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("keyup", handleKeyUp);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("keyup", handleKeyUp);
      if (judgementTimerRef.current != null) {
        window.clearTimeout(judgementTimerRef.current);
      }
    };
  }, [bindings, chart.notes]);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const context = canvas.getContext("2d");
    if (!context) return;
    const { width, height } = canvasSize;
    if (!width || !height) return;

    const anchor = Math.max(
      0,
      currentTimeMs > 0
        ? currentTimeMs
        : selection?.startMs ?? chart.notes[0]?.time_ms ?? 0,
    );
    const top = 42;
    const judgeY = height - 66;
    const playfieldHeight = judgeY - top;
    const laneWidth = width / keys;
    const pastWindow = 700;
    const futureWindow = 5_800;
    const timeToY = (timeMs: number) =>
      judgeY - ((timeMs - anchor) / futureWindow) * playfieldHeight;

    const bg = context.createLinearGradient(0, 0, 0, height);
    bg.addColorStop(0, "#141824");
    bg.addColorStop(1, "#090b11");
    context.clearRect(0, 0, width, height);
    context.fillStyle = bg;
    context.fillRect(0, 0, width, height);

    const currentSection = sections.find(
      (section) => anchor >= section.start_ms && anchor < section.end_ms,
    );
    if (currentSection) {
      context.fillStyle = `rgba(215, 255, 79, ${
        0.02 + currentSection.intensity * 0.035
      })`;
      context.fillRect(0, top, width, playfieldHeight);
    }

    for (let lane = 0; lane < keys; lane += 1) {
      const x = lane * laneWidth;
      context.fillStyle =
        lane % 2 === 0 ? "rgba(255,255,255,.018)" : "rgba(0,0,0,.08)";
      context.fillRect(x, top, laneWidth, playfieldHeight);
      context.strokeStyle = "rgba(255,255,255,.07)";
      context.lineWidth = 1;
      context.beginPath();
      context.moveTo(x, top);
      context.lineTo(x, judgeY);
      context.stroke();

      context.fillStyle = "rgba(231,235,224,.5)";
      context.font = "600 10px Inter, sans-serif";
      context.textAlign = "center";
      context.fillText(`${lane + 1}`, x + laneWidth / 2, 24);

      if (pressedLanes.includes(lane)) {
        const pressedGlow = context.createLinearGradient(0, judgeY - 100, 0, judgeY);
        pressedGlow.addColorStop(0, "rgba(215,255,79,0)");
        pressedGlow.addColorStop(1, "rgba(215,255,79,.24)");
        context.fillStyle = pressedGlow;
        context.fillRect(x + 1, judgeY - 100, laneWidth - 2, 100);
      }
    }
    context.beginPath();
    context.moveTo(width, top);
    context.lineTo(width, judgeY);
    context.stroke();

    const beatMs = bpm > 0 ? 60_000 / bpm : 500;
    const firstBeat =
      Math.floor((anchor - pastWindow) / beatMs) * beatMs;
    context.lineWidth = 1;
    for (
      let beatTime = firstBeat;
      beatTime <= anchor + futureWindow;
      beatTime += beatMs
    ) {
      const y = timeToY(beatTime);
      if (y < top || y > judgeY + 20) continue;
      const beatIndex = Math.round(beatTime / beatMs);
      context.strokeStyle =
        beatIndex % 4 === 0
          ? "rgba(215,255,79,.18)"
          : "rgba(255,255,255,.055)";
      context.beginPath();
      context.moveTo(0, y);
      context.lineTo(width, y);
      context.stroke();
    }

    for (const note of visibleNotes) {
      if (note.time_ms < anchor - pastWindow) continue;
      const lane = Math.min(keys - 1, Math.max(0, note.lane));
      const color = LANE_COLORS[lane % LANE_COLORS.length];
      const x = lane * laneWidth + 7;
      const noteWidth = Math.max(8, laneWidth - 14);
      const startY = timeToY(note.time_ms);
      const endY =
        note.end_time_ms == null ? startY : timeToY(note.end_time_ms);

      if (note.end_time_ms != null) {
        const bodyTop = Math.max(top, Math.min(startY, endY));
        const bodyBottom = Math.min(judgeY + 12, Math.max(startY, endY));
        context.fillStyle = `${color}35`;
        context.fillRect(
          x + noteWidth * 0.24,
          bodyTop,
          noteWidth * 0.52,
          Math.max(4, bodyBottom - bodyTop),
        );
        context.strokeStyle = `${color}95`;
        context.strokeRect(
          x + noteWidth * 0.24,
          bodyTop,
          noteWidth * 0.52,
          Math.max(4, bodyBottom - bodyTop),
        );
      }

      if (startY >= top - 12 && startY <= judgeY + 16) {
        context.shadowColor = color;
        context.shadowBlur = 10;
        context.fillStyle = color;
        context.beginPath();
        context.roundRect(x, startY - 5, noteWidth, 10, 3);
        context.fill();
        context.shadowBlur = 0;
        if (note.locked) {
          context.fillStyle = "#090b10";
          context.fillRect(x + noteWidth - 6, startY - 3, 3, 6);
        }
      }
    }

    const judgeGradient = context.createLinearGradient(0, judgeY - 3, width, judgeY + 3);
    judgeGradient.addColorStop(0, "#71d7ff");
    judgeGradient.addColorStop(0.5, "#f3f6e9");
    judgeGradient.addColorStop(1, "#d7ff4f");
    context.fillStyle = judgeGradient;
    context.shadowColor = "#d7ff4f";
    context.shadowBlur = 12;
    context.fillRect(0, judgeY - 2, width, 3);
    context.shadowBlur = 0;

    context.fillStyle = "rgba(9,11,16,.82)";
    context.fillRect(0, judgeY + 2, width, height - judgeY);
  }, [
    bpm,
    canvasSize,
    chart.notes,
    chart.profile.keys,
    currentTimeMs,
    keys,
    pressedLanes,
    sections,
    selection?.startMs,
    visibleNotes,
  ]);

  const anchor =
    currentTimeMs > 0
      ? currentTimeMs
      : selection?.startMs ?? chart.notes[0]?.time_ms ?? 0;
  const activeLocked = chart.locked_ranges.some(
    (range) => anchor >= range.start_ms && anchor < range.end_ms,
  );

  return (
    <section className="mania-preview-card">
      <header className="preview-header">
        <div>
          <span className="eyebrow">LIVE MANIA PREVIEW</span>
          <strong>{keys}K · {chart.profile.name}</strong>
        </div>
        <div className="preview-status">
          {activeLocked ? (
            <>
              <LockKeyhole size={14} />
              锁定段
            </>
          ) : (
            <>
              <MousePointer2 size={14} />
              跟随播放
            </>
          )}
          <span className="mono">{formatTime(Math.min(anchor, durationMs))}</span>
        </div>
      </header>
      <div ref={hostRef} className="mania-canvas-host">
        <canvas ref={canvasRef} aria-label={`${keys} 键谱面实时预览`} />
        <div className="preview-input-overlay" aria-live="polite">
          <span>
            试打
            {bindings.map((binding, lane) => (
              <kbd
                key={binding.code}
                className={pressedLanes.includes(lane) ? "is-pressed" : ""}
              >
                {binding.label}
              </kbd>
            ))}
          </span>
          {judgement && (
            <strong className={`judgement ${judgement.toLowerCase()}`}>
              {judgement}
            </strong>
          )}
        </div>
      </div>
    </section>
  );
}
