import {useCallback, useEffect, useState} from 'react';
import {publicGetJson, type ReleaseContext} from './api';
import {readPreparedCataloguePage} from './catalogueFirstPage';

export type PodCollectionPage = {items:Record<string,any>[];total:number;limit:number;offset:number};
type Reader<T> = (url: string, signal: AbortSignal) => Promise<T>;
const isDefaultOrganPage = (path: string | null) =>
  path === '/api/organs?limit=12&offset=0' || path === '/api/organs?offset=0&limit=12';
export async function podJson<T>(url: string, options: RequestInit = {}): Promise<T> {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || data.errors?.map((item: {message:string}) => item.message).join('; ') || `Request failed (${response.status})`);
  return data;
}
export function usePodRead<T>(url: string | null, read: Reader<T> = publicGetJson) {
  const [retry, setRetry] = useState(0);
  const [state, setState] = useState<{url:string; read:Reader<T>; data?:T; error?:string}>();
  useEffect(() => {
    if (!url) return;
    const controller = new AbortController();
    read(url, controller.signal).then(data => setState({url, read, data})).catch(error => {
      if (!controller.signal.aborted) setState({url, read, error: String(error.message || error)});
    });
    return () => controller.abort();
  }, [url, read, retry]);
  return {...(state?.url === url && state.read === read ? state : {}), retry: () => {setState(undefined); setRetry(value => value + 1);}};
}

export async function readPodCollectionPage(url: string, context: ReleaseContext | null, signal: AbortSignal): Promise<PodCollectionPage> {
  if (isDefaultOrganPage(url) && context) {
    const initial = await readPreparedCataloguePage('organs', context, signal);
    if (initial) return {items:initial.items.slice(0,12), total:initial.total, limit:12, offset:0};
  }
  signal.throwIfAborted();
  return publicGetJson<PodCollectionPage>(url,signal);
}

export function usePodCollectionRead(url: string | null, context: ReleaseContext | null) {
  const paired = isDefaultOrganPage(url) ? context : null;
  const read = useCallback((path: string, signal: AbortSignal) => readPodCollectionPage(path, paired, signal), [paired]);
  return usePodRead(url, read);
}
export function downloadPodJson(value: unknown, filename: string) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2) + '\n'], {type: 'application/json'}));
  const anchor = document.createElement('a'); anchor.href = url; anchor.download = filename; anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
