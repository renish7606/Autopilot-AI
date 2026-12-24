import { useEffect, useRef, type ReactNode } from "react";
import { X } from "lucide-react";

export default function Modal({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} className="modal scroll" aria-label={title} onCancel={event => { event.stopPropagation(); close(); }}
    onClick={e => { if (e.target === ref.current) close(); }}>
    <div>
      <div className="panel-title"><h2>{title}</h2><button className="icon-button" aria-label={"Close " + title} onClick={close}><X size={18}/></button></div>
      {children}
    </div>
  </dialog>;
}
