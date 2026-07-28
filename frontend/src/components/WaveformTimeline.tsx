import {
  AlertTriangle,
  AudioLines,
  Gauge,
  Pause,
  Play,
  Repeat2,
  ScanLine,
  ZoomIn,
} from "lucide-react";
import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from "react";
import WaveSurfer from "wavesurfer.js";
import RegionsPlugin, {
  type Region,
} from "wavesurfer.js/dist/plugins/regions.esm.js";
import type { BeatPoint, LockedRange, SelectionRange } from "../types";
import { clamp, formatTime } from "../utils";

interface WaveformTimelineProps {
  audioUrl: string;
  durationMs: number;
  waveformPeaks?: number[];
  selection: SelectionRange | null;
  beats?: BeatPoint[];
  lockedRanges?: LockedRange[];
  onSelectionChange: (selection: SelectionRange) => void;
  onTimeChange?: (timeMs: number) => void;
  compact?: boolean;
}

export interface WaveformTimelineHandle {
  audition: (
    startMs: number,
    endMs: number,
    options?: { loop?: boolean; metronome?: boolean },
  ) => void;
}

export const WaveformTimeline = forwardRef<
  WaveformTimelineHandle,
  WaveformTimelineProps
>(function WaveformTimeline(
  {
    audioUrl,
    durationMs,
    waveformPeaks = [],
    selection,
    beats = [],
    lockedRanges = [],
    onSelectionChange,
    onTimeChange,
    compact = false,
  },
  forwardedRef,
) {
  const containerRef = useRef<HTMLDivElement>(null);
  const waveRef = useRef<WaveSurfer | null>(null);
  const regionsRef = useRef<RegionsPlugin | null>(null);
  const activeRegionRef = useRef<Region | null>(null);
  const syncingRef = useRef(false);
  const selectionCallbackRef = useRef(onSelectionChange);
  const timeCallbackRef = useRef(onTimeChange);
  const loopRef = useRef(false);
  const metronomeRef = useRef(false);
  const beatsRef = useRef(beats);
  const lastBeatIndexRef = useRef(-1);
  const clickContextRef = useRef<AudioContext | null>(null);
  const selectionRef = useRef(selection);
  const [ready, setReady] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [currentMs, setCurrentMs] = useState(0);
  const [zoom, setZoom] = useState(42);
  const [loop, setLoop] = useState(false);
  const [metronome, setMetronome] = useState(false);
  const [playbackRate, setPlaybackRate] = useState(1);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    selectionCallbackRef.current = onSelectionChange;
  }, [onSelectionChange]);

  useEffect(() => {
    timeCallbackRef.current = onTimeChange;
  }, [onTimeChange]);

  useEffect(() => {
    loopRef.current = loop;
  }, [loop]);

  useEffect(() => {
    metronomeRef.current = metronome;
    lastBeatIndexRef.current = -1;
  }, [metronome]);

  useEffect(() => {
    beatsRef.current = beats;
    lastBeatIndexRef.current = -1;
  }, [beats]);

  useEffect(() => {
    selectionRef.current = selection;
  }, [selection]);

  useEffect(() => {
    if (!containerRef.current) return;
    setReady(false);
    setPlaying(false);
    setError(null);

    const regions = RegionsPlugin.create();
    const wave = WaveSurfer.create({
      container: containerRef.current,
      url: audioUrl,
      height: compact ? 72 : 112,
      waveColor: "#4c5368",
      progressColor: "#d7ff4f",
      cursorColor: "#f3f6e9",
      cursorWidth: 1,
      barWidth: 2,
      barGap: 2,
      barRadius: 2,
      normalize: true,
      minPxPerSec: zoom,
      autoScroll: true,
      autoCenter: true,
      peaks: waveformPeaks.length > 0 ? [waveformPeaks] : undefined,
      duration: durationMs > 0 ? durationMs / 1000 : undefined,
      plugins: [regions],
    });

    waveRef.current = wave;
    regionsRef.current = regions;

    const disableDrag = regions.enableDragSelection(
      {
        color: "rgba(215, 255, 79, 0.14)",
        minLength: 0.25,
      },
      4,
    );

    const unsubReady = wave.on("ready", () => {
      setReady(true);
      setError(null);
    });
    const unsubPlay = wave.on("play", () => setPlaying(true));
    const unsubPause = wave.on("pause", () => setPlaying(false));
    const unsubError = wave.on("error", (cause) => {
      const message = cause instanceof Error ? cause.message : "音频载入失败";
      setError(message);
    });
    const unsubTime = wave.on("timeupdate", (time) => {
      const timeMs = Math.round(time * 1000);
      setCurrentMs(timeMs);
      timeCallbackRef.current?.(timeMs);

      if (metronomeRef.current && beatsRef.current.length > 0) {
        let low = 0;
        let high = beatsRef.current.length - 1;
        let beatIndex = -1;
        while (low <= high) {
          const middle = (low + high) >> 1;
          if (beatsRef.current[middle].time_ms <= timeMs + 35) {
            beatIndex = middle;
            low = middle + 1;
          } else {
            high = middle - 1;
          }
        }
        const beat = beatsRef.current[beatIndex];
        if (
          beat &&
          beatIndex !== lastBeatIndexRef.current &&
          Math.abs(timeMs - beat.time_ms) <= 120
        ) {
          lastBeatIndexRef.current = beatIndex;
          const context = clickContextRef.current;
          if (context) {
            const oscillator = context.createOscillator();
            const gain = context.createGain();
            const start = context.currentTime;
            oscillator.type = "sine";
            oscillator.frequency.value = beat.downbeat ? 1_180 : 860;
            gain.gain.setValueAtTime(0.0001, start);
            gain.gain.exponentialRampToValueAtTime(
              beat.downbeat ? 0.13 : 0.075,
              start + 0.003,
            );
            gain.gain.exponentialRampToValueAtTime(0.0001, start + 0.055);
            oscillator.connect(gain);
            gain.connect(context.destination);
            oscillator.start(start);
            oscillator.stop(start + 0.06);
          }
        }
      }

      const active = selectionRef.current;
      if (
        loopRef.current &&
        active &&
        timeMs >= active.endMs - 8 &&
        active.endMs > active.startMs
      ) {
        wave.setTime(active.startMs / 1000);
        void wave.play();
      }
    });

    const applyRegion = (region: Region) => {
      if (syncingRef.current || region.id.startsWith("lock-")) return;
      const previous = activeRegionRef.current;
      if (previous && previous !== region && !previous.isRemoved) {
        previous.remove();
      }
      region.setOptions({
        id: "active-selection",
        color: "rgba(215, 255, 79, 0.14)",
        drag: true,
        resize: true,
      });
      activeRegionRef.current = region;
      selectionCallbackRef.current({
        startMs: Math.max(0, Math.round(region.start * 1000)),
        endMs: Math.max(0, Math.round(region.end * 1000)),
      });
    };

    const unsubRegionCreated = regions.on("region-created", applyRegion);
    const unsubRegionUpdated = regions.on("region-updated", applyRegion);

    return () => {
      disableDrag();
      unsubReady();
      unsubPlay();
      unsubPause();
      unsubError();
      unsubTime();
      unsubRegionCreated();
      unsubRegionUpdated();
      wave.destroy();
      const context = clickContextRef.current;
      if (context && context.state !== "closed") {
        void context.close();
      }
      clickContextRef.current = null;
      waveRef.current = null;
      regionsRef.current = null;
      activeRegionRef.current = null;
    };
  }, [audioUrl, compact, durationMs, waveformPeaks]);

  useEffect(() => {
    const wave = waveRef.current;
    if (!wave || !ready) return;
    wave.zoom(zoom);
  }, [ready, zoom]);

  useEffect(() => {
    waveRef.current?.setPlaybackRate(playbackRate, true);
  }, [playbackRate]);

  const enableClickTrack = () => {
    const AudioContextConstructor =
      window.AudioContext ??
      (
        window as typeof window & {
          webkitAudioContext?: typeof AudioContext;
        }
      ).webkitAudioContext;
    if (AudioContextConstructor && !clickContextRef.current) {
      clickContextRef.current = new AudioContextConstructor();
    }
    void clickContextRef.current?.resume();
  };

  useImperativeHandle(
    forwardedRef,
    () => ({
      audition: (startMs, _endMs, options = {}) => {
        const wave = waveRef.current;
        if (!wave || !ready) return;
        selectionRef.current = {
          startMs: Math.max(0, startMs),
          endMs: Math.max(startMs, _endMs),
        };
        if (options.metronome ?? true) {
          enableClickTrack();
          metronomeRef.current = true;
          lastBeatIndexRef.current = -1;
          setMetronome(true);
        }
        if (options.loop ?? true) {
          loopRef.current = true;
          setLoop(true);
        }
        wave.setTime(Math.max(0, startMs) / 1000);
        void wave.play();
      },
    }),
    [ready],
  );

  useEffect(() => {
    const regions = regionsRef.current;
    if (!regions || !ready) return;

    syncingRef.current = true;
    regions.clearRegions();
    activeRegionRef.current = null;

    lockedRanges.forEach((range) => {
      regions.addRegion({
        id: `lock-${range.id}`,
        start: range.start_ms / 1000,
        end: range.end_ms / 1000,
        color: "rgba(111, 125, 255, 0.18)",
        drag: false,
        resize: false,
      });
    });

    if (selection && selection.endMs > selection.startMs) {
      activeRegionRef.current = regions.addRegion({
        id: "active-selection",
        start: selection.startMs / 1000,
        end: selection.endMs / 1000,
        color: "rgba(215, 255, 79, 0.14)",
        drag: true,
        resize: true,
        minLength: 0.25,
      });
    }
    syncingRef.current = false;
  }, [lockedRanges, ready, selection]);

  const playSelection = () => {
    const wave = waveRef.current;
    if (!wave || !selection) return;
    wave.setTime(selection.startMs / 1000);
    void wave.play();
  };

  const toggleMetronome = () => {
    const next = !metronome;
    if (next) {
      enableClickTrack();
    }
    setMetronome(next);
  };

  return (
    <section className={`waveform-shell ${compact ? "is-compact" : ""}`}>
      <header className="waveform-toolbar">
        <div className="transport">
          <button
            type="button"
            className="transport-button"
            onClick={() => void waveRef.current?.playPause()}
            disabled={!ready}
            aria-label={playing ? "暂停" : "播放"}
          >
            {playing ? <Pause size={17} /> : <Play size={17} fill="currentColor" />}
          </button>
          <button
            type="button"
            className="tool-button"
            onClick={playSelection}
            disabled={!ready || !selection}
          >
            <ScanLine size={15} />
            播放选区
          </button>
          <button
            type="button"
            className={`tool-button ${loop ? "is-active" : ""}`}
            onClick={() => setLoop((value) => !value)}
            disabled={!selection}
            aria-pressed={loop}
          >
            <Repeat2 size={15} />
            循环
          </button>
          <button
            type="button"
            className={`tool-button ${metronome ? "is-active" : ""}`}
            onClick={toggleMetronome}
            disabled={!ready || beats.length === 0}
            aria-pressed={metronome}
            title={beats.length === 0 ? "尚无可用拍点" : "播放节拍器"}
          >
            <AudioLines size={15} />
            节拍器
          </button>
        </div>

        <div className="wave-readout">
          <span className="mono">{formatTime(currentMs)}</span>
          <span className="readout-divider">/</span>
          <span className="mono subdued">{formatTime(durationMs)}</span>
        </div>

        <label className="rate-control">
          <Gauge size={14} />
          <select
            value={playbackRate}
            onChange={(event) => setPlaybackRate(Number(event.target.value))}
            aria-label="试听速度"
          >
            {[0.5, 0.75, 1, 1.25, 1.5].map((rate) => (
              <option value={rate} key={rate}>
                {rate.toFixed(2).replace(/\.?0+$/, "")}×
              </option>
            ))}
          </select>
        </label>

        <label className="zoom-control">
          <ZoomIn size={15} />
          <input
            type="range"
            min={16}
            max={160}
            value={zoom}
            onChange={(event) => setZoom(Number(event.target.value))}
            aria-label="波形缩放"
          />
        </label>
      </header>

      <div className="waveform-stage">
        {!ready && !error && (
          <div className="waveform-loading">
            <AudioLines size={18} />
            正在读取波形…
          </div>
        )}
        {error && (
          <div className="waveform-error">
            <AlertTriangle size={17} />
            {error}
          </div>
        )}
        <div ref={containerRef} className="waveform-canvas" />
      </div>

      <footer className="waveform-footer">
        <span>拖拽波形创建选区；蓝色区域为已锁定段落</span>
        {selection && (
          <span className="selection-readout mono">
            {formatTime(selection.startMs)} — {formatTime(selection.endMs)}
            <b>
              {Math.max(
                0,
                clamp(selection.endMs, 0, durationMs) -
                  clamp(selection.startMs, 0, durationMs),
              ) / 1000}
              s
            </b>
          </span>
        )}
      </footer>
    </section>
  );
});
