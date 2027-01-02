"use client";

/**
 * Slide-over drawer for the owner's war-room notes and private local pictures
 * (Step F, F-3 PR 5, §4.1, D12).
 * Owner text is always escaped and wrapped in `data-owner-note="true"`.
 * Pictures default to private and carry the plan's local-only notice.
 */

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  createObservation,
  deleteObservation,
  listObservations,
  ObservationsApiError,
  observationPictureUrl,
  updateObservation,
  uploadObservationPicture,
  type ObservationRecord,
  type ObservationsResponse,
  type PictureMime,
} from "@/lib/api/observations";

export const LOCAL_ONLY_PICTURE_NOTICE = "Stored locally only; never leaves this machine";
const MAX_NOTE_CHARS = 4000;
const MAX_PICTURE_BYTES = 8 * 1024 * 1024;
const ALLOWED_MIMES: ReadonlySet<string> = new Set<PictureMime>(["image/png", "image/jpeg", "image/webp"]);

export interface NotesApiClient {
  listObservations: typeof listObservations;
  createObservation: typeof createObservation;
  updateObservation: typeof updateObservation;
  uploadObservationPicture: typeof uploadObservationPicture;
  deleteObservation: typeof deleteObservation;
  observationPictureUrl: typeof observationPictureUrl;
}

const DEFAULT_API: NotesApiClient = {
  listObservations,
  createObservation,
  updateObservation,
  uploadObservationPicture,
  deleteObservation,
  observationPictureUrl,
};

export interface NotesDrawerProps {
  open: boolean;
  onClose: () => void;
  study: string;
  chartMaxDateSeen: string;
  onDirtyChange?: (dirty: boolean) => void;
  api?: Partial<NotesApiClient>;
}

interface PendingPictureUpload {
  readonly observationId: string;
  readonly file: File;
}

function isAbortError(err: unknown): boolean {
  return typeof err === "object" && err !== null && "name" in err && (err as { name?: unknown }).name === "AbortError";
}

function formatUtcDate(iso: string): string {
  return iso.slice(0, 16).replace("T", " ") + " UTC";
}

export function NotesDrawer({ open, onClose, study, chartMaxDateSeen, onDirtyChange, api: apiOverrides }: NotesDrawerProps) {
  const api = useMemo<NotesApiClient>(() => ({ ...DEFAULT_API, ...apiOverrides }), [apiOverrides]);

  const [notebook, setNotebook] = useState<ObservationsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [conflict, setConflict] = useState(false);

  const [noteText, setNoteText] = useState("");
  const [seenDate, setSeenDate] = useState(chartMaxDateSeen);
  const [containsPrivate, setContainsPrivate] = useState(true);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [pendingPicture, setPendingPicture] = useState<PendingPictureUpload | null>(null);
  const [fileError, setFileError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingText, setEditingText] = useState("");
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const wasOpenRef = useRef(open);

  useEffect(() => {
    if (open && !wasOpenRef.current) {
      setSeenDate(chartMaxDateSeen);
    }
    wasOpenRef.current = open;
  }, [open, chartMaxDateSeen]);

  const editingDirty = useMemo(() => {
    if (!editingId) return false;
    const orig = (notebook?.observations ?? []).find((o) => o.observation_id === editingId);
    return editingText.trim() !== (orig?.text ?? "").trim();
  }, [editingId, editingText, notebook?.observations]);

  const hasDirtyWork =
    saving || pendingPicture !== null || noteText.trim().length > 0 || selectedFile !== null || editingDirty;
  useEffect(() => {
    onDirtyChange?.(hasDirtyWork);
  }, [hasDirtyWork, onDirtyChange]);
  useEffect(() => () => { onDirtyChange?.(false); }, [onDirtyChange]);

  const loadNotes = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.listObservations({ pillar: "btc_war_room" }, { signal });
      if (signal?.aborted) return;
      setNotebook(res);
      setConflict(false);
    } catch (err) {
      if (isAbortError(err)) return;
      setError(err instanceof Error ? err.message : "Could not load your notes.");
    } finally {
      if (!signal?.aborted) setLoading(false);
    }
  }, [api]);

  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    void loadNotes(ctrl.signal);
    return () => ctrl.abort();
  }, [open, loadNotes]);

  useEffect(() => {
    if (!open || typeof window === "undefined") return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    setFileError(null);
    const file = e.target.files?.[0] ?? null;
    if (!file) {
      setSelectedFile(null);
      return;
    }
    if (!ALLOWED_MIMES.has(file.type)) {
      setFileError("Choose a PNG, JPEG, or WebP picture.");
      setSelectedFile(null);
      return;
    }
    if (file.size > MAX_PICTURE_BYTES) {
      setFileError("Picture must be 8 MB or smaller.");
      setSelectedFile(null);
      return;
    }
    setSelectedFile(file);
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = noteText.trim();
    if (!cleaned && !selectedFile) {
      setError("Write a note or choose a picture first.");
      return;
    }
    setSaving(true);
    setError(null);
    let createdObservationId: string | null = null;
    const fileToUpload = selectedFile;
    try {
      const rev = notebook?.revision ?? 0;
      const created = await api.createObservation({
        revision: rev,
        pillar: "btc_war_room",
        kind: fileToUpload ? "picture" : "note",
        study,
        chart_max_date_seen: seenDate.trim() || null,
        text: cleaned,
        contains_private: containsPrivate,
      });
      createdObservationId = created.observation.observation_id;
      let latest = created.observations;
      setNotebook(latest);
      setConflict(false);
      setNoteText("");
      setFileError(null);
      setContainsPrivate(true);

      if (fileToUpload) {
        const mime = fileToUpload.type as PictureMime;
        const uploaded = await api.uploadObservationPicture(
          createdObservationId,
          latest.revision,
          fileToUpload,
          mime,
        );
        latest = uploaded.observations;
        setNotebook(latest);
        setPendingPicture(null);
      }
      setSelectedFile(null);
      if (fileInputRef.current) fileInputRef.current.value = "";
    } catch (err) {
      if (createdObservationId && fileToUpload) {
        setPendingPicture({ observationId: createdObservationId, file: fileToUpload });
        setSelectedFile(null);
        if (fileInputRef.current) fileInputRef.current.value = "";
      }
      if (err instanceof ObservationsApiError && err.isConflict) {
        setConflict(true);
        setError(
          createdObservationId
            ? "Your note was saved, but your notes changed in another tab before the picture uploaded. Reload, then try the picture again."
            : "Your notes changed in another tab. Reload before saving again.",
        );
      } else if (createdObservationId) {
        setError(
          err instanceof Error
            ? `Your note was saved, but the picture could not be uploaded (${err.message}).`
            : "Your note was saved, but the picture could not be uploaded.",
        );
      } else {
        setError(err instanceof Error ? err.message : "Could not save your note.");
      }
    } finally {
      setSaving(false);
    }
  };

  const handleRetryPicture = async () => {
    if (!pendingPicture) return;
    setSaving(true);
    setError(null);
    try {
      const mime = pendingPicture.file.type as PictureMime;
      const uploaded = await api.uploadObservationPicture(
        pendingPicture.observationId,
        notebook?.revision ?? 0,
        pendingPicture.file,
        mime,
      );
      setNotebook(uploaded.observations);
      setConflict(false);
      setPendingPicture(null);
    } catch (err) {
      if (err instanceof ObservationsApiError && err.isConflict) {
        setConflict(true);
        setError("Your notes changed in another tab. Reload before uploading the picture again.");
      } else {
        setError(err instanceof Error ? err.message : "Could not upload the picture.");
      }
    } finally {
      setSaving(false);
    }
  };

  const handleSaveEdit = async (obs: ObservationRecord) => {
    setSaving(true);
    setError(null);
    try {
      const res = await api.updateObservation(obs.observation_id, {
        revision: notebook?.revision ?? 0,
        pillar: obs.pillar,
        kind: obs.kind,
        study: obs.study,
        chart_max_date_seen: obs.chart_max_date_seen,
        text: editingText.trim(),
        contains_private: obs.contains_private,
      });
      setNotebook(res.observations);
      setConflict(false);
      setEditingId(null);
      setEditingText("");
    } catch (err) {
      if (err instanceof ObservationsApiError && err.isConflict) {
        setConflict(true);
        setError("Your notes changed in another tab. Reload before saving again.");
      } else {
        setError(err instanceof Error ? err.message : "Could not update your note.");
      }
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (obs: ObservationRecord) => {
    setSaving(true);
    setError(null);
    try {
      const res = await api.deleteObservation(obs.observation_id, notebook?.revision ?? 0);
      setNotebook(res.observations);
      setConflict(false);
      if (editingId === obs.observation_id) setEditingId(null);
      if (pendingPicture?.observationId === obs.observation_id) setPendingPicture(null);
    } catch (err) {
      if (err instanceof ObservationsApiError && err.isConflict) {
        setConflict(true);
        setError("Your notes changed in another tab. Reload before deleting.");
      } else {
        setError(err instanceof Error ? err.message : "Could not delete your note.");
      }
    } finally {
      setSaving(false);
    }
  };

  if (!open) return null;

  const notes = (notebook?.observations ?? []).filter((o) => !o.deleted);

  return (
    <div className="wr-drawer-backdrop" data-testid="wr-notes-drawer-backdrop">
      <aside
        className="wr-drawer"
        role="dialog"
        aria-modal="true"
        aria-label="Your war-room notes"
        data-testid="wr-notes-drawer"
      >
        <div className="wr-drawer__head">
          <h2 className="wr-drawer__title">Your notes</h2>
          <button
            type="button"
            className="wr-btn"
            aria-label="Close notes drawer"
            data-testid="wr-notes-close"
            onClick={onClose}
          >
            Close
          </button>
        </div>

        {(notebook?.near_limit || notebook?.pictures_near_limit) && (
          <div className="wr-notice wr-notice--warn" role="status" data-testid="wr-notes-near-limit">
            Your notes folder is above 80% of its storage cap. Nothing is removed automatically.
          </div>
        )}

        {conflict && (
          <div className="wr-notice wr-notice--warn" role="alert" data-testid="wr-notes-conflict">
            <span>Your notes changed in another tab.</span>
            <button
              type="button"
              className="wr-btn"
              aria-label="Reload notes"
              data-testid="wr-notes-reload"
              onClick={() => void loadNotes()}
            >
              Reload
            </button>
          </div>
        )}

        {error && (
          <div className="wr-notice wr-notice--warn" role="alert" data-testid="wr-notes-error">
            {error}
          </div>
        )}

        {pendingPicture && (
          <div className="wr-notice wr-notice--warn" role="status" data-testid="wr-notes-picture-retry-banner">
            <span>
              Picture not uploaded yet for your saved note (<span data-owner-note="true">{pendingPicture.file.name}</span>).
            </span>
            <div className="wr-note-card__actions">
              <button
                type="button"
                className="wr-btn wr-btn--primary"
                disabled={saving}
                aria-label="Upload picture again"
                data-testid="wr-notes-picture-retry"
                onClick={() => void handleRetryPicture()}
              >
                Upload picture again
              </button>
              <button
                type="button"
                className="wr-btn"
                disabled={saving}
                aria-label="Discard failed picture"
                data-testid="wr-notes-picture-discard"
                onClick={() => {
                  setPendingPicture(null);
                  setError(null);
                }}
              >
                Discard
              </button>
            </div>
          </div>
        )}

        <form className="wr-drawer__form" onSubmit={(e) => void handleCreate(e)} data-testid="wr-notes-form">
          <label className="wr-field">
            <span>Write a note (up to 4,000 characters)</span>
            <textarea
              className="wr-textarea"
              rows={4}
              maxLength={MAX_NOTE_CHARS}
              placeholder="Write what you see on the chart…"
              aria-label="Your note text"
              data-owner-note="true"
              data-testid="wr-notes-textarea"
              value={noteText}
              onChange={(e) => setNoteText(e.target.value)}
            />
          </label>

          <div className="wr-drawer__row">
            <label className="wr-field">
              <span>Last chart date seen (blank = today)</span>
              <input
                type="date"
                className="wr-input"
                aria-label="Last chart date seen"
                data-testid="wr-notes-date-input"
                value={seenDate}
                onChange={(e) => setSeenDate(e.target.value)}
              />
            </label>

            <label className="wr-field">
              <span>Add a picture (PNG, JPEG, or WebP)</span>
              <input
                ref={fileInputRef}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                aria-label="Add a local picture"
                data-testid="wr-notes-file-input"
                onChange={handleFileChange}
              />
            </label>
          </div>

          {fileError && (
            <div className="wr-notice wr-notice--warn" role="alert" data-testid="wr-notes-file-error">
              {fileError}
            </div>
          )}

          <label className="wr-check">
            <input
              type="checkbox"
              aria-label="Mark picture as private"
              data-testid="wr-notes-private-checkbox"
              checked={containsPrivate}
              onChange={(e) => setContainsPrivate(e.target.checked)}
            />
            <span>Private picture (default)</span>
          </label>

          <p className="wr-drawer__privacy-note" data-testid="wr-notes-local-only">
            {LOCAL_ONLY_PICTURE_NOTICE}
          </p>

          <button
            type="submit"
            className="wr-btn wr-btn--primary"
            disabled={saving}
            aria-label="Save note"
            data-testid="wr-notes-save"
          >
            {saving ? "Saving…" : "Save note"}
          </button>
        </form>

        <div className="wr-drawer__list" data-testid="wr-notes-list">
          {loading && !notebook ? (
            <p className="wr-drawer__empty">Loading your notes…</p>
          ) : notes.length === 0 ? (
            <p className="wr-drawer__empty" data-testid="wr-notes-empty">
              No saved notes yet.
            </p>
          ) : (
            notes.map((obs) => (
              <article key={obs.observation_id} className="wr-note-card" data-testid={`wr-note-card-${obs.observation_id}`}>
                <div className="wr-note-card__meta">
                  <span>{formatUtcDate(obs.observation_created_utc)}</span>
                  <span>Seen up to {obs.chart_max_date_seen}</span>
                  {obs.picture_file && (
                    <span className="wr-tag" data-testid={`wr-note-privacy-${obs.observation_id}`}>
                      {obs.contains_private ? "Private · local only" : "Local only"}
                    </span>
                  )}
                </div>

                {editingId === obs.observation_id ? (
                  <div className="wr-note-card__edit">
                    <textarea
                      className="wr-textarea"
                      rows={3}
                      maxLength={MAX_NOTE_CHARS}
                      aria-label="Edit note text"
                      data-owner-note="true"
                      data-testid={`wr-note-edit-input-${obs.observation_id}`}
                      value={editingText}
                      onChange={(e) => setEditingText(e.target.value)}
                    />
                    <div className="wr-note-card__actions">
                      <button
                        type="button"
                        className="wr-btn wr-btn--primary"
                        disabled={saving}
                        aria-label="Save edited note"
                        data-testid={`wr-note-edit-save-${obs.observation_id}`}
                        onClick={() => void handleSaveEdit(obs)}
                      >
                        Save
                      </button>
                      <button
                        type="button"
                        className="wr-btn"
                        aria-label="Cancel editing note"
                        onClick={() => {
                          setEditingId(null);
                          setEditingText("");
                        }}
                      >
                        Cancel
                      </button>
                    </div>
                  </div>
                ) : (
                  obs.text && (
                    <p
                      className="wr-note-card__text"
                      data-owner-note="true"
                      data-testid={`wr-note-text-${obs.observation_id}`}
                    >
                      {obs.text}
                    </p>
                  )
                )}

                {obs.picture_file && (
                  <div className="wr-note-card__pic">
                    <img
                      src={api.observationPictureUrl(obs.observation_id)}
                      alt="Saved chart picture"
                      loading="lazy"
                    />
                  </div>
                )}

                {editingId !== obs.observation_id && (
                  <div className="wr-note-card__actions">
                    <button
                      type="button"
                      className="wr-btn"
                      aria-label="Edit note"
                      data-testid={`wr-note-edit-${obs.observation_id}`}
                      onClick={() => {
                        setEditingId(obs.observation_id);
                        setEditingText(obs.text);
                      }}
                    >
                      Edit
                    </button>
                    <button
                      type="button"
                      className="wr-btn"
                      disabled={saving}
                      aria-label="Delete note"
                      data-testid={`wr-note-delete-${obs.observation_id}`}
                      onClick={() => void handleDelete(obs)}
                    >
                      Delete
                    </button>
                  </div>
                )}
              </article>
            ))
          )}
        </div>
      </aside>
    </div>
  );
}
