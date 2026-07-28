import {
  ChevronDown,
  Dices,
  Gauge,
  Layers3,
  LoaderCircle,
  Music2,
  Sparkles,
  Waves,
} from "lucide-react";
import type { ChartProfile, ChartStyle } from "../types";
import { STYLE_LABELS } from "../types";
import { clamp } from "../utils";

interface ProfilePanelProps {
  profile: ChartProfile;
  variants: number;
  busy: boolean;
  onProfileChange: (profile: ChartProfile) => void;
  onVariantsChange: (variants: number) => void;
  onGenerate: () => Promise<void>;
}

function difficultyLabel(value: number): string {
  if (value <= 3) return "入门";
  if (value <= 7) return "进阶";
  if (value <= 11) return "高难";
  if (value <= 15) return "Expert";
  return "Extreme";
}

function chaosLabel(value: number): string {
  if (value < 20) return "高度规律";
  if (value < 45) return "自然变化";
  if (value < 70) return "技术向";
  return "高混乱";
}

export function ProfilePanel({
  profile,
  variants,
  busy,
  onProfileChange,
  onVariantsChange,
  onGenerate,
}: ProfilePanelProps) {
  const patch = <K extends keyof ChartProfile>(
    key: K,
    value: ChartProfile[K],
  ) => onProfileChange({ ...profile, [key]: value });

  const setKeys = (keys: 4 | 7) => {
    const nextStyle =
      keys === 4 && profile.style === "o2jam" ? "balanced" : profile.style;
    const compatibleSecondary =
      keys === 4 && profile.secondary_style === "o2jam"
        ? null
        : profile.secondary_style;
    const nextSecondary =
      compatibleSecondary === nextStyle ? null : compatibleSecondary;
    onProfileChange({
      ...profile,
      keys,
      style: nextStyle,
      secondary_style: nextSecondary,
      max_chord_size: clamp(profile.max_chord_size, 1, keys),
      name: keys === 7 && nextStyle === "o2jam" ? "O2Jam" : profile.name,
    });
  };

  const randomSeed = () => {
    const buffer = new Uint32Array(1);
    crypto.getRandomValues(buffer);
    patch("seed", buffer[0] & 0x7fffffff);
  };

  const styles = Object.entries(STYLE_LABELS) as [
    ChartStyle,
    (typeof STYLE_LABELS)[ChartStyle],
  ][];

  return (
    <section className="profile-panel panel">
      <header className="section-heading">
        <div>
          <span className="eyebrow">GENERATION PROFILE</span>
          <h3>谱面性格</h3>
        </div>
        <span className="profile-summary">
          {profile.keys}K · Lv.{profile.difficulty} · Chaos {profile.chaos}
        </span>
      </header>

      <div className="key-switch" role="group" aria-label="键数">
        <button
          type="button"
          className={profile.keys === 4 ? "is-selected" : ""}
          onClick={() => setKeys(4)}
        >
          <span className="keycaps" aria-hidden="true">
            <i />
            <i />
            <i />
            <i />
          </span>
          <strong>4K</strong>
          <small>紧凑双手</small>
        </button>
        <button
          type="button"
          className={profile.keys === 7 ? "is-selected" : ""}
          onClick={() => setKeys(7)}
        >
          <span className="keycaps seven" aria-hidden="true">
            <i />
            <i />
            <i />
            <i />
            <i />
            <i />
            <i />
          </span>
          <strong>7K</strong>
          <small>宽轨 / O2Jam</small>
        </button>
      </div>

      <div className="profile-ranges">
        <label className="profile-range">
          <div>
            <span>
              <Gauge size={16} />
              难度
            </span>
            <strong>
              {profile.difficulty}
              <small>/ 20 · {difficultyLabel(profile.difficulty)}</small>
            </strong>
          </div>
          <input
            className="accent-range"
            type="range"
            min={1}
            max={20}
            value={profile.difficulty}
            onChange={(event) => patch("difficulty", Number(event.target.value))}
          />
          <div className="range-scale">
            <span>入门</span>
            <span>Expert</span>
            <span>Extreme</span>
          </div>
        </label>

        <label className="profile-range chaos-range">
          <div>
            <span>
              <Sparkles size={16} />
              混乱度
            </span>
            <strong>
              {profile.chaos}
              <small>/ 100 · {chaosLabel(profile.chaos)}</small>
            </strong>
          </div>
          <input
            className="accent-range purple"
            type="range"
            min={0}
            max={100}
            value={profile.chaos}
            onChange={(event) => patch("chaos", Number(event.target.value))}
          />
          <div className="range-scale">
            <span>规律</span>
            <span>变化</span>
            <span>混乱</span>
          </div>
        </label>
      </div>

      <fieldset className="style-picker">
        <legend>风格</legend>
        <div>
          {styles.map(([value, copy]) => {
            const disabled = value === "o2jam" && profile.keys !== 7;
            return (
              <button
                type="button"
                key={value}
                className={profile.style === value ? "is-selected" : ""}
                disabled={disabled}
                onClick={() => {
                  onProfileChange({
                    ...profile,
                    style: value,
                    secondary_style:
                      profile.secondary_style === value
                        ? null
                        : profile.secondary_style,
                    name: value === "o2jam" ? "O2Jam" : profile.name,
                  });
                }}
                title={disabled ? "O2Jam 风格仅支持 7K" : copy.detail}
              >
                <strong>{copy.label}</strong>
                <small>{copy.detail}</small>
              </button>
            );
          })}
        </div>
      </fieldset>

      <label className="field secondary-skill">
        <span>辅助技能（可选）</span>
        <select
          value={profile.secondary_style ?? ""}
          onChange={(event) =>
            patch(
              "secondary_style",
              event.target.value
                ? (event.target.value as ChartStyle)
                : null,
            )
          }
        >
          <option value="">无 · 保持主技能纯度</option>
          {styles.map(([value, copy]) => (
            <option
              key={value}
              value={value}
              disabled={
                value === profile.style ||
                (value === "o2jam" && profile.keys !== 7)
              }
            >
              {copy.label}
            </option>
          ))}
        </select>
      </label>

      <label className="profile-range ln-range">
        <div>
          <span>
            <Waves size={16} />
            LN 比例
          </span>
          <strong>{Math.round(profile.ln_ratio * 100)}%</strong>
        </div>
        <input
          className="accent-range cyan"
          type="range"
          min={0}
          max={80}
          value={Math.round(profile.ln_ratio * 100)}
          onChange={(event) =>
            patch("ln_ratio", Number(event.target.value) / 100)
          }
        />
      </label>

      <div className="seed-row">
        <label className="field">
          <span>Seed</span>
          <div className="seed-input">
            <input
              type="number"
              min={0}
              max={2_147_483_647}
              value={profile.seed}
              onChange={(event) =>
                patch(
                  "seed",
                  clamp(Number(event.target.value), 0, 2_147_483_647),
                )
              }
            />
            <button type="button" onClick={randomSeed} aria-label="随机 seed">
              <Dices size={17} />
            </button>
          </div>
        </label>

        <div className="variant-control">
          <span>一次生成</span>
          <div>
            {[1, 2, 3].map((value) => (
              <button
                type="button"
                key={value}
                className={variants === value ? "is-selected" : ""}
                onClick={() => onVariantsChange(value)}
              >
                {value}
              </button>
            ))}
          </div>
          <small>个确定性变体</small>
        </div>
      </div>

      <details className="advanced-settings">
        <summary>
          <span>
            <Layers3 size={16} />
            高级约束
          </span>
          <ChevronDown size={16} />
        </summary>
        <div className="advanced-grid">
          <label className="field">
            <span>峰值 NPS</span>
            <input
              type="number"
              min={1}
              max={100}
              step={0.5}
              placeholder="自动"
              value={profile.max_nps ?? ""}
              onChange={(event) =>
                patch(
                  "max_nps",
                  event.target.value ? Number(event.target.value) : null,
                )
              }
            />
          </label>
          <label className="field">
            <span>最大连续 Jack</span>
            <input
              type="number"
              min={1}
              max={32}
              value={profile.max_jack}
              onChange={(event) =>
                patch("max_jack", Number(event.target.value))
              }
            />
          </label>
          <label className="field">
            <span>最大 Chord</span>
            <input
              type="number"
              min={1}
              max={profile.keys}
              value={profile.max_chord_size}
              onChange={(event) =>
                patch(
                  "max_chord_size",
                  clamp(Number(event.target.value), 1, profile.keys),
                )
              }
            />
          </label>
          <label className="field">
            <span>基础细分</span>
            <select
              value={profile.min_subdivision}
              onChange={(event) =>
                patch(
                  "min_subdivision",
                  Number(event.target.value) as 4 | 8 | 12 | 16 | 24 | 32,
                )
              }
            >
              {[4, 8, 12, 16, 24, 32].map((value) => (
                <option key={value} value={value}>
                  1/{value}
                </option>
              ))}
            </select>
          </label>
          <label className="field checkbox-field">
            <span>高难自动加细</span>
            <input
              type="checkbox"
              checked={profile.auto_subdivision}
              onChange={(event) =>
                patch("auto_subdivision", event.target.checked)
              }
            />
            <small>D14+ 解锁 1/24，D18+ 解锁 1/32</small>
          </label>
          <label className="mini-range">
            <span>
              Chord <b>{Math.round(profile.chord_ratio * 100)}%</b>
            </span>
            <input
              type="range"
              min={0}
              max={80}
              value={Math.round(profile.chord_ratio * 100)}
              onChange={(event) =>
                patch("chord_ratio", Number(event.target.value) / 100)
              }
            />
          </label>
          <label className="mini-range">
            <span>
              左右手平衡 <b>{Math.round(profile.hand_balance * 100)}%</b>
            </span>
            <input
              type="range"
              min={0}
              max={100}
              value={Math.round(profile.hand_balance * 100)}
              onChange={(event) =>
                patch("hand_balance", Number(event.target.value) / 100)
              }
            />
          </label>
          <label className="mini-range">
            <span>
              鼓点强调 <b>{Math.round(profile.percussion_emphasis * 100)}%</b>
            </span>
            <input
              type="range"
              min={0}
              max={100}
              value={Math.round(profile.percussion_emphasis * 100)}
              onChange={(event) =>
                patch(
                  "percussion_emphasis",
                  Number(event.target.value) / 100,
                )
              }
            />
          </label>
        </div>
      </details>

      <button
        type="button"
        className="button primary generate-button"
        onClick={() => void onGenerate()}
        disabled={busy}
      >
        {busy ? (
          <LoaderCircle className="spin" size={18} />
        ) : (
          <Music2 size={18} />
        )}
        {busy ? "正在编排…" : `生成 ${variants} 个谱面变体`}
      </button>
      <p className="generation-note">
        <Sparkles size={13} />
        相同分析、配置与 seed 会得到相同谱面。
      </p>
    </section>
  );
}
