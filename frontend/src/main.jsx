import { useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Library, originalUrl } from './Library.jsx';
import { PdfReader } from './PdfReader.jsx';
import './styles.css';

const examples = [
  { query: 'left join', mode: 'keyword' },
  { query: 'how do i keep all rows from the first table?', mode: 'semantic' },
];

const demoExamples = [
  { query: 'Compressor X7 filter inspection', mode: 'keyword' },
  { query: 'Where do I return borrowed gear?', mode: 'semantic' },
  { query: 'When does the maintenance hall close on Saturdays?', mode: 'answer' },
];

const modes = {
  keyword: { label: 'Keyword', help: 'Find passages containing every search word.' },
  semantic: { label: 'Semantic', help: 'Find passages with a similar meaning.' },
  hybrid: { label: 'Hybrid', help: 'Find related passages and rank how well they answer your query.' },
  answer: { label: 'Answer', help: 'Get an answer with details and sources from your files.' },
};

function AnswerReferences({ references, sources, onOpenPdf }) {
  return references?.map((number) => {
    const source = sources[number - 1];
    if (!source) return null;
    const label = source.page_number == null ? source.name : `${source.name}, page ${source.page_number}`;
    return source.page_number == null ? (
      <a className="answer-reference" key={number} href={originalUrl(source.file_id)}
        target="_blank" rel="noreferrer" aria-label={label}>[{number}]</a>
    ) : (
      <button type="button" className="file-button answer-reference" key={number} aria-label={label}
        onClick={() => onOpenPdf(source.file_id, source.name, source.page_number, source.quote)}>[{number}]</button>
    );
  });
}

function AnswerPoint({ point }) {
  const [heading, ...lines] = point.split('\n');
  const bullet = /^[•●▪◦]\s*/;
  if (lines.length < 2 || !lines.every((line) => bullet.test(line))) return point;

  return (
    <>
      <strong>{heading.replace(/^\d+[.)]\s+/, '')}</strong>
      <ul className="answer-point-details">
        {lines.map((line, index) => <li key={index}>{line.replace(bullet, '')}</li>)}
      </ul>
    </>
  );
}

function App() {
  const [readOnly, setReadOnly] = useState(null);

  useEffect(() => {
    const controller = new AbortController();
    fetch('/api/config', { signal: controller.signal })
      .then((response) => response.ok ? response.json() : null)
      .then((config) => { if (config) setReadOnly(config.read_only); })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  const [query, setQuery] = useState('');
  const [selectedMode, setMode] = useState(null);
  const mode = selectedMode ?? (readOnly ? 'semantic' : 'keyword');
  const [pending, setPending] = useState(false);
  const [results, setResults] = useState(null);
  const [answer, setAnswer] = useState(null);
  const [error, setError] = useState('');
  const [pdf, setPdf] = useState(null);

  async function search(searchQuery, searchMode) {
    setPending(true);
    setError('');
    setResults(null);
    setAnswer(null);

    try {
      const q = searchQuery.trim();
      const asking = searchMode === 'answer';
      const params = new URLSearchParams({ q, mode: searchMode });
      const response = asking ? await fetch('/api/answer', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ q }),
      }) : await fetch(`/api/search?${params}`);
      const body = await response.json().catch(() => null);
      const valid = asking ? Array.isArray(body?.sources) : Array.isArray(body);
      if (!response.ok || !valid) {
        throw new Error(typeof body?.detail === 'string' ? body.detail : 'Search is unavailable. Check that FastAPI is running.');
      }
      if (asking) setAnswer(body);
      else setResults(body);
    } catch (failure) {
      setError(failure instanceof TypeError ? 'Could not connect to the search server.' : failure.message);
    } finally {
      setPending(false);
    }
  }

  function submit(event) {
    event.preventDefault();
    if (query.trim()) search(query, mode);
  }

  function tryExample(example) {
    setQuery(example.query);
    setMode(example.mode);
    search(example.query, example.mode);
  }

  function openPdf(id, name, page, passage = '') {
    setPdf((current) => {
      if (page == null && current?.id === id) return { ...current };
      return { id, name, page: page ?? 1, passage };
    });
  }

  return (
    <>
      <header className="masthead">
        <div className="brand"><span className="brand-mark" aria-hidden="true" />FindAgain</div>
      </header>
      <div className={pdf ? 'workspace workspace-with-reader' : 'workspace'}>
        <main>
          <h1>Find your files</h1>
          <p className="intro">Search inside your notes, PDFs, and screenshots.</p>

          <form className="search-card" onSubmit={submit}>
            <label className="query-label" htmlFor="query">Search your collection</label>
            <div className="search-row">
              <input id="query" type="search" value={query} onChange={(event) => setQuery(event.target.value)}
                placeholder="Enter words or ask a question" maxLength={500} required disabled={pending} />
              <button className="search-button" type="submit" disabled={pending || !query.trim()}>
                {mode === 'answer' ? 'Ask' : 'Search'}
              </button>
            </div>
            <fieldset disabled={pending}>
              <legend>Search mode</legend>
              <div className="mode-options">
                {Object.entries(modes).map(([option, details]) => (
                  <label className="mode" key={option}>
                    <input type="radio" name="mode" value={option} checked={mode === option}
                      onChange={() => setMode(option)} />
                    <span>{details.label}</span>
                  </label>
                ))}
              </div>
            </fieldset>
            <p className="mode-help">{modes[mode].help}</p>
          </form>

          <div className="examples">
            <span>Try an example</span>
            {(readOnly ? demoExamples : examples).map((example) => (
              <button type="button" key={example.mode} disabled={pending} onClick={() => tryExample(example)}>
                {example.query}
              </button>
            ))}
          </div>

          <section className="results" aria-label="Search results">
            {pending && <p role="status">{mode === 'answer' ? 'Reading passages and checking the answer…' : 'Searching your files…'}</p>}
            {error && <p className="error" role="alert">{error}</p>}
            {answer && !answer.text && <p role="status">I couldn’t produce a supported answer from your files.</p>}
            {answer?.text && (
              <div className="answer-card">
                <h2 role="status">{answer.extractive ? 'Relevant excerpts from your files' : 'Generated answer · check the citations'}</h2>
                <p className="answer-text">{answer.text}
                  <AnswerReferences references={answer.source_refs?.[0]} sources={answer.sources} onOpenPdf={openPdf} />
                </p>
                {answer.points?.length > 0 && (
                  <ul className="answer-points">
                    {answer.points.map((point, index) => <li key={point}><AnswerPoint point={point} />
                      <AnswerReferences references={answer.source_refs?.[index + 1]} sources={answer.sources} onOpenPdf={openPdf} />
                    </li>)}
                  </ul>
                )}
                <h3>Source excerpts</h3>
                <ol className="answer-sources">
                  {answer.sources.map((source, index) => (
                    <li key={index}>
                      {source.page_number != null ? (
                        <button type="button" className="file-button"
                          onClick={() => openPdf(source.file_id, source.name, source.page_number, source.quote)}>
                          {source.name} · Page {source.page_number}
                        </button>
                      ) : (
                        <a href={originalUrl(source.file_id)} target="_blank" rel="noreferrer">{source.name}</a>
                      )}
                      <blockquote>{source.quote}</blockquote>
                    </li>
                  ))}
                </ol>
              </div>
            )}
            {results?.length === 0 && <p role="status">No matches found.</p>}
            {results?.length > 0 && (
              <>
                <h2 role="status">{results.length} {results.length === 1 ? 'match' : 'matches'}</h2>
                <ul className="result-list">
                  {results.map((result) => (
                    <li key={`${result.file_id}-${result.page_number}`}>
                      <div className="result-heading">
                        <h3>{result.page_number != null ? (
                          <button type="button" className="file-button"
                            onClick={() => openPdf(result.file_id, result.name, result.page_number, result.snippet)}>
                            {result.name}
                          </button>
                        ) : (
                          <a href={originalUrl(result.file_id)} target="_blank" rel="noreferrer">{result.name}</a>
                        )}</h3>
                        <div className="result-meta">
                          {result.page_number != null && <span>Page {result.page_number}</span>}
                          {result.similarity != null && <span>Similarity {result.similarity.toFixed(3)}</span>}
                        </div>
                      </div>
                      <p>{result.snippet}</p>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </section>
          <Library readOnly={readOnly} onOpenPdf={openPdf} onFileChanged={(id, file) => {
            setResults(null);
            setAnswer(null);
            setPdf((current) => current?.id === id ? (file ? { ...current, name: file.name } : null) : current);
          }} />
        </main>
        {pdf && <PdfReader selection={pdf} onClose={() => setPdf(null)}
          onPage={(page) => setPdf({ ...pdf, page, passage: '' })} />}
      </div>
    </>
  );
}

createRoot(document.getElementById('root')).render(<App />);
