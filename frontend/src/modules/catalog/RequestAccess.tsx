import { useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { post } from "../../lib/api";
import { useAccessRequests, useInvalidate } from "../../lib/queries";
import { Drawer } from "../../ui/Drawer";
import { Icon } from "../../ui/Icons";
import { errorText, useToast } from "../../ui/Toast";

type Target = { table_id: number; name: string } | { data_product_id: number; name: string };

/**
 * "Request access" for a table or a data product. If this person already has a request waiting,
 * the button becomes a note that links to MyCat instead, so nobody asks twice.
 */
export function RequestAccessButton({ target }: { target: Target }) {
  const [open, setOpen] = useState(false);
  const mine = useAccessRequests().data?.mine ?? [];
  const waiting = mine.find(r => r.status === "pending" &&
    ("table_id" in target ? r.target_type === "table" && r.table_id === target.table_id
                          : r.target_type === "product" && r.data_product_id === target.data_product_id));
  if (waiting) return (
    <Link to="/me" className="hit flex items-center gap-1.5 text-sm font-medium"><Icon.clock size={16} />Access requested, waiting</Link>
  );
  return (
    <>
      <button type="button" className="btn btn-secondary" onClick={() => setOpen(true)}><Icon.key size={16} />Request access</button>
      <RequestForm open={open} target={target} onClose={() => setOpen(false)} />
    </>
  );
}

function RequestForm({ open, target, onClose }: { open: boolean; target: Target; onClose: () => void }) {
  const toast = useToast();
  const invalidate = useInvalidate();
  const [access, setAccess] = useState<"read" | "write">("read");
  const [reason, setReason] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => { if (open) { setAccess("read"); setReason(""); } }, [open]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    const { name, ...ids } = target;
    try {
      await post("/api/access-requests", { ...ids, access, reason });
      toast(`Asked for ${access} access to ${name}. The owner will decide; you'll see it in MyCat.`);
      onClose();
    } catch (err) { toast(errorText(err), true); }
    finally { setSaving(false); }
    invalidate();
  };

  return (
    <Drawer open={open} onClose={onClose} title="Request access" sub={<span className="mono break-all">{target.name}</span>}
            foot={<><button type="button" className="btn btn-ghost btn-lg" onClick={onClose}>Cancel</button><div className="flex-1" />
                    <button type="submit" form="access-form" className="btn btn-primary btn-lg" disabled={saving}>Send request</button></>}>
      <form id="access-form" onSubmit={submit} className="flex flex-col gap-[18px]">
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className="label mb-1.5">What you need</legend>
          {([["read", "Read", "See and query the data."], ["write", "Write", "Also change it. Owners approve this less often."]] as const).map(([v, label, hint]) => (
            <label key={v} className={`flex cursor-pointer items-start gap-3 rounded-xl border p-3.5 ${access === v ? "border-brand bg-brand-soft/40" : "border-slate-200"}`}>
              <input type="radio" name="access" className="mt-0.5 h-[18px] w-[18px] accent-brand" checked={access === v} onChange={() => setAccess(v)} />
              <span><span className="block text-sm font-semibold">{label}</span><span className="block text-[13px] text-muted">{hint}</span></span>
            </label>
          ))}
        </fieldset>
        <label className="flex flex-col gap-1.5"><span className="label">Why do you need it?</span>
          <textarea className="input" required maxLength={2000} placeholder="Monthly sales report for the North region"
                    value={reason} onChange={e => setReason(e.target.value)} /></label>
        <p className="hint m-0 text-[13px]">The data product's owner decides. Once approved, whoever manages the platform runs the grant; CatOS shows them the exact statement.</p>
      </form>
    </Drawer>
  );
}
