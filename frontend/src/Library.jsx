import { useEffect, useState } from 'react';

export function originalUrl(fileId) {
  return `/api/files/${fileId}`;
}

export function Library({ onOpenPdf, onFileChanged, readOnly }) {
  const [files, setFiles] = useState(null);
  const [selected, setSelected] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [uploadError, setUploadError] = useState('');
  const [success, setSuccess] = useState('');
  const [managing, setManaging] = useState(false);

  async function manage(file, removing) {
    const name = removing ? null : window.prompt('Rename file', file.name);
    if (removing ? !window.confirm(`Permanently remove "${file.name}" from FindAgain?`) : !name?.trim() || name.trim() === file.name) return;
    setManaging(true);
    setUploadError('');
    setSuccess('');
    try {
      const response = await fetch(originalUrl(file.id), {
        method: removing ? 'DELETE' : 'PATCH',
        headers: { 'X-FindAgain-Upload': '1', 'Content-Type': 'application/json' },
        body: removing ? undefined : JSON.stringify({ name }),
      });
      if (!response.ok) {
        const error = await response.json().catch(() => null);
        throw new Error(typeof error?.detail === 'string' ? error.detail : 'Could not update the file.');
      }
      const updated = removing ? null : await response.json();
      setFiles((current) => [...current.filter((item) => item.id !== file.id), ...(updated ? [updated] : [])]
        .sort((first, second) => first.name.localeCompare(second.name)));
      onFileChanged(file.id, updated);
      setSuccess(removing ? `Removed ${file.name}.` : `Renamed to ${updated.name}.`);
    } catch (error) {
      setUploadError(error.message);
    } finally {
      setManaging(false);
    }
  }

  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/files', { signal: controller.signal })
      .then((response) => {
        if (!response.ok) throw new Error('File list unavailable. Check that FastAPI is running.');
        return response.json();
      })
      .then(setFiles)
      .catch((error) => {
        if (error.name !== 'AbortError') setLoadError('Could not load the file list.');
      });
    return () => controller.abort();
  }, []);

  async function upload(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = new FormData(form);
    setUploading(true);
    setUploadError('');
    setSuccess('');

    try {
      const response = await fetch('/api/files', {
        method: 'POST',
        headers: { 'X-FindAgain-Upload': '1' },
        body,
      });
      const file = await response.json();
      if (!response.ok) throw new Error(typeof file.detail === 'string' ? file.detail : 'Could not upload this file.');

      setFiles((current) => [...current, file].sort((first, second) => first.name.localeCompare(second.name)));
      form.reset();
      setSelected(false);
      setSuccess(`${file.name} is ready to search.`);
    } catch (error) {
      setUploadError(error instanceof TypeError || error instanceof SyntaxError ? 'Upload unavailable. Check that FastAPI is running.' : error.message);
    } finally {
      setUploading(false);
    }
  }

  return (
    <section className="library" aria-labelledby="library-title">
      <div className="library-heading">
        <h2 id="library-title">{readOnly ? "Demo documents" : "Your files"}</h2>
        {files !== null && <span>{files.length} {files.length === 1 ? 'file' : 'files'}</span>}
      </div>
      {readOnly === false && <form className="upload" onSubmit={upload}>
        <label htmlFor="file">Add a file</label>
        <div className="upload-row">
          <input id="file" name="file" type="file" accept=".pdf,.png,.jpg,.jpeg,.txt,.md"
            onChange={(event) => setSelected(event.target.files.length > 0)} disabled={uploading} required />
          <button className="search-button" type="submit" disabled={files === null || !selected || uploading}>
            {uploading ? 'Indexing…' : 'Upload'}
          </button>
        </div>
      </form>}
      {success && <p role="status">{success}</p>}
      {uploadError && <p className="error" role="alert">{uploadError}</p>}
      {loadError && <p className="error" role="alert">{loadError}</p>}
      {files === null && !loadError && <p role="status">Loading files…</p>}
      {files?.length === 0 && <p>No files indexed yet.</p>}
      {files?.length > 0 && (
        <ul className="file-list">
          {files.map((file) => <li key={file.id}>
            {file.kind === 'pdf' ? (
              <button type="button" className="file-button" onClick={() => onOpenPdf(file.id, file.name)}>
                {file.name}
              </button>
            ) : (
              <a href={originalUrl(file.id)} target="_blank" rel="noreferrer">{file.name}</a>
            )}
            {readOnly === false && file.uploaded && <span className="file-actions">
              <button type="button" disabled={managing} onClick={() => manage(file, false)}>Rename</button>
              <button type="button" disabled={managing} onClick={() => manage(file, true)}>Remove</button>
            </span>}
          </li>)}
        </ul>
      )}
    </section>
  );
}
