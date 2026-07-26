import {
  FileAudio,
  FolderLock,
  LoaderCircle,
  UploadCloud,
  X,
} from "lucide-react";
import {
  type DragEvent,
  type FormEvent,
  useEffect,
  useRef,
  useState,
} from "react";
import { formatFileSize } from "../utils";

interface ImportDialogProps {
  open: boolean;
  busy: boolean;
  onClose: () => void;
  onSubmit: (input: {
    audio: File;
    title: string;
    artist: string;
    creator: string;
  }) => Promise<void>;
}

const SUPPORTED_AUDIO = ".mp3,.ogg,.wav,.flac,.m4a";

function filenameToTitle(filename: string): string {
  return filename.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " ").trim();
}

export function ImportDialog({
  open,
  busy,
  onClose,
  onSubmit,
}: ImportDialogProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [artist, setArtist] = useState("Unknown Artist");
  const [creator, setCreator] = useState("PulseForge");
  const [dragging, setDragging] = useState(false);

  useEffect(() => {
    if (!open) return;
    setFile(null);
    setTitle("");
    setArtist("Unknown Artist");
    setCreator("PulseForge");
    setDragging(false);
  }, [open]);

  if (!open) return null;

  const selectFile = (next: File | undefined) => {
    if (!next) return;
    setFile(next);
    if (!title) setTitle(filenameToTitle(next.name));
  };

  const handleDrop = (event: DragEvent<HTMLButtonElement>) => {
    event.preventDefault();
    setDragging(false);
    selectFile(event.dataTransfer.files[0]);
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!file || !title.trim() || busy) return;
    await onSubmit({
      audio: file,
      title: title.trim(),
      artist: artist.trim() || "Unknown Artist",
      creator: creator.trim() || "PulseForge",
    });
  };

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={onClose}>
      <section
        className="modal-card import-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby="import-title"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <header className="modal-header">
          <div>
            <span className="eyebrow">NEW LOCAL PROJECT</span>
            <h2 id="import-title">导入一首音乐</h2>
          </div>
          <button
            type="button"
            className="icon-button"
            aria-label="关闭"
            onClick={onClose}
            disabled={busy}
          >
            <X size={18} />
          </button>
        </header>

        <form onSubmit={handleSubmit}>
          <input
            ref={inputRef}
            className="visually-hidden"
            type="file"
            accept={SUPPORTED_AUDIO}
            onChange={(event) => selectFile(event.currentTarget.files?.[0])}
          />
          <button
            type="button"
            className={`drop-zone ${dragging ? "is-dragging" : ""} ${
              file ? "has-file" : ""
            }`}
            onClick={() => inputRef.current?.click()}
            onDragEnter={(event) => {
              event.preventDefault();
              setDragging(true);
            }}
            onDragOver={(event) => event.preventDefault()}
            onDragLeave={() => setDragging(false)}
            onDrop={handleDrop}
          >
            <span className="drop-icon">
              {file ? <FileAudio size={26} /> : <UploadCloud size={26} />}
            </span>
            {file ? (
              <>
                <strong>{file.name}</strong>
                <span>{formatFileSize(file.size)} · 点击可更换</span>
              </>
            ) : (
              <>
                <strong>拖入音频，或点击选择</strong>
                <span>MP3 · OGG · WAV · FLAC · M4A，最大 500 MB</span>
              </>
            )}
          </button>

          <div className="form-grid import-fields">
            <label className="field field-wide">
              <span>标题</span>
              <input
                value={title}
                onChange={(event) => setTitle(event.target.value)}
                placeholder="例如：Night Drive"
                maxLength={200}
                required
              />
            </label>
            <label className="field">
              <span>艺术家</span>
              <input
                value={artist}
                onChange={(event) => setArtist(event.target.value)}
                maxLength={200}
              />
            </label>
            <label className="field">
              <span>制谱者</span>
              <input
                value={creator}
                onChange={(event) => setCreator(event.target.value)}
                maxLength={100}
              />
            </label>
          </div>

          <div className="privacy-note">
            <FolderLock size={17} />
            <span>
              音频只保存在这台电脑。请仅导入你有权处理和游玩的内容。
            </span>
          </div>

          <footer className="modal-actions">
            <button
              type="button"
              className="button secondary"
              onClick={onClose}
              disabled={busy}
            >
              取消
            </button>
            <button
              type="submit"
              className="button primary"
              disabled={!file || !title.trim() || busy}
            >
              {busy ? (
                <>
                  <LoaderCircle className="spin" size={17} />
                  正在导入
                </>
              ) : (
                <>
                  <UploadCloud size={17} />
                  创建并分析
                </>
              )}
            </button>
          </footer>
        </form>
      </section>
    </div>
  );
}
