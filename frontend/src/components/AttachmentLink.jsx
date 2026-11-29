import React, { useState } from 'react';
import api from '../api/client';
import { extractApiError } from '../utils/format';

const INTERNAL_PREFIX = '/api/v1/assignments/files/';

// Decide how an attachment URL may be used. Only uploaded files (server paths) and plain http(s)
// links are ever made clickable; anything else (javascript:, data:, ...) is shown as text.
export function classifyAttachment(url) {
  if (!url || typeof url !== 'string') return { kind: 'none' };
  if (url.startsWith(INTERNAL_PREFIX)) {
    return { kind: 'internal', path: url.slice('/api/v1'.length) };
  }
  try {
    const parsed = new URL(url);
    if (parsed.protocol === 'http:' || parsed.protocol === 'https:') {
      return { kind: 'external', href: parsed.href, host: parsed.host };
    }
  } catch {
    // fall through
  }
  return { kind: 'invalid' };
}

function displayName(path) {
  const last = decodeURIComponent(path.split('/').pop() || 'attachment');
  return last.replace(/^[0-9a-f]{32}_/, '') || 'attachment';
}

export default function AttachmentLink({ url, className = '', children }) {
  const [error, setError] = useState('');
  const info = classifyAttachment(url);

  if (info.kind === 'none') return null;

  if (info.kind === 'invalid') {
    return <span className="text-slate-500 text-[11px] break-all">{String(url)}</span>;
  }

  if (info.kind === 'external') {
    return (
      <a
        href={info.href}
        target="_blank"
        rel="noopener noreferrer nofollow"
        title={`External link to ${info.host} (opens another website)`}
        className={className}
      >
        {children}
      </a>
    );
  }

  // Uploaded file: needs the Authorization header, so it is fetched with the API client and saved
  // from memory (a plain link would be sent without the token and rejected).
  const download = async () => {
    setError('');
    try {
      const res = await api.get(info.path, { responseType: 'blob' });
      const blobUrl = window.URL.createObjectURL(res.data);
      const link = document.createElement('a');
      link.href = blobUrl;
      link.setAttribute('download', displayName(info.path));
      document.body.appendChild(link);
      link.click();
      link.remove();
      window.URL.revokeObjectURL(blobUrl);
    } catch (err) {
      let detail = extractApiError(err, 'Could not download the file.');
      if (err.response?.status === 404) {
        detail = 'This file is no longer available. Please ask for it to be submitted again.';
      }
      setError(detail);
    }
  };

  return (
    <span className="inline-flex flex-col items-start gap-0.5">
      <button type="button" onClick={download} className={`${className} cursor-pointer`}>
        {children}
      </button>
      {error && <span className="text-[10px] text-rose-600">{error}</span>}
    </span>
  );
}
