import { useEffect, useRef, useState } from 'react';

export function PdfReader({ selection, onPage, onClose }) {
  const { id, name, page, passage } = selection;
  const params = passage ? `?${new URLSearchParams({ passage })}` : '';
  const url = `/api/files/${id}/pages/${page}${params}`;
  const reader = useRef(null);
  const viewport = useRef(null);
  const pageImage = useRef(null);
  const [view, setView] = useState(null);
  const current = view?.url === url ? view : null;

  useEffect(() => {
    const controller = new AbortController();
    let objectUrl;
    setView(null);

    async function loadPage() {
      try {
        const response = await fetch(url, { signal: controller.signal });
        if (!response.ok) {
          const error = await response.json().catch(() => null);
          throw new Error(error?.detail || 'Could not load this PDF page.');
        }
        const image = await response.blob();
        if (controller.signal.aborted) return;

        objectUrl = URL.createObjectURL(image);
        const matchTop = response.headers.get('X-PDF-Match-Top');
        setView({
          url,
          image: objectUrl,
          count: Number(response.headers.get('X-PDF-Page-Count')),
          matchTop: matchTop === null ? null : Number(matchTop),
        });
      } catch (error) {
        if (!controller.signal.aborted) setView({ url, error: error.message });
      }
    }

    loadPage();
    return () => {
      controller.abort();
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [url]);

  function scrollToPassage() {
    if (!pageImage.current || !current) return;
    const offset = current.matchTop === null ? 0 : current.matchTop * pageImage.current.clientHeight - 24;
    viewport.current.scrollTop = Math.max(0, offset);
  }

  useEffect(() => {
    reader.current.focus({ preventScroll: true });
    reader.current.scrollIntoView({ block: 'nearest' });
    if (pageImage.current?.complete) scrollToPassage();
  }, [selection]);

  return (
    <aside className="pdf-reader" ref={reader} tabIndex={-1} aria-labelledby="pdf-name">
      <div className="pdf-toolbar">
        <h2 id="pdf-name">{name}</h2>
        <button type="button" onClick={onClose}>Close</button>
      </div>
      <div className="pdf-navigation">
        <button type="button" disabled={page === 1 || !current?.image} onClick={() => onPage(page - 1)}>Previous</button>
        <span role="status">Page {page}{current?.count ? ` of ${current.count}` : ''}</span>
        <button type="button" disabled={!current?.count || page >= current.count} onClick={() => onPage(page + 1)}>Next</button>
        <a href={`/api/files/${id}`} download={name}>Download PDF</a>
      </div>
      <div className="pdf-viewport" ref={viewport} tabIndex={0} aria-label="PDF page">
        {!current && <p role="status">Loading PDF page…</p>}
        {current?.error && <p className="error" role="alert">{current.error}</p>}
        {current?.image && <img key={current.image} src={current.image} ref={pageImage} onLoad={scrollToPassage}
          alt={`${name}, page ${page}${current.matchTop === null ? '' : `. Underlined passage: ${passage}`}`} />}
      </div>
      {current?.image && passage && current.matchTop === null && (
        <p className="pdf-note" role="status">The passage could not be located on this page.</p>
      )}
    </aside>
  );
}
