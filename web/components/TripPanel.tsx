"use client";
import React, { useEffect, useState } from "react";
import { Slot, TripContext } from "@/lib/types";

type Props = {
  open: boolean;
  onClose: () => void;
  context: TripContext | null;
  busy?: boolean;
  onAction: (action: any) => void;
  onPatch: (ops: { op: string; path: string; value?: any }[]) => Promise<void>;
};

const LABELS: Record<string, string> = {
  "shared.origin_city": "From", "shared.destination_city": "Destination", "shared.start_date": "Start date", "shared.end_date": "End date",
  "shared.party": "Travelers", "shared.budget": "Budget", "shared.trip_style": "Trip style",
  "flight.cabin": "Cabin", "flight.trip_type": "Trip type", "flight.nonstop_only": "Nonstop",
  "hotel.city": "Hotel city", "hotel.check_in": "Check-in", "hotel.check_out": "Check-out", "hotel.area": "Area",
  "hotel.star_rating_min": "Min stars", "hotel.room_count": "Rooms",
  "transfer.direction": "Transfer", "transfer.airport": "Airport", "transfer.address": "Address", "transfer.pickup_time": "Pickup time", "transfer.passengers": "Passengers",
  "car_rental.driver_age": "Driver age", "car_rental.car_class": "Car class", "car_rental.pickup_datetime": "Car pickup", "car_rental.dropoff_datetime": "Car drop-off",
  "activities.interests": "Interests", "itinerary.pace": "Pace",
};
const GROUPS: [string, string[]][] = [
  ["Shared trip", ["shared.origin_city", "shared.destination_city", "shared.start_date", "shared.end_date", "shared.party", "shared.budget", "shared.trip_style"]],
  ["Flight", ["flight.cabin", "flight.trip_type", "flight.nonstop_only"]],
  ["Hotel", ["hotel.city", "hotel.check_in", "hotel.check_out", "hotel.area", "hotel.star_rating_min", "hotel.room_count"]],
  ["Transfer", ["transfer.direction", "transfer.airport", "transfer.address", "transfer.pickup_time", "transfer.passengers"]],
  ["Car rental", ["car_rental.driver_age", "car_rental.car_class", "car_rental.pickup_datetime", "car_rental.dropoff_datetime"]],
  ["Activities & plan", ["activities.interests", "itinerary.pace"]],
];

function fmtValue(slot: Slot<any>): string {
  const v: any = slot.value;
  if (v == null) return "";
  if (typeof v === "object") {
    if (typeof v.name === "string") return v.name;
    if (typeof v.adults === "number") return `${v.adults} adult${v.adults === 1 ? "" : "s"}` + (v.children ? `, ${v.children} ${v.children === 1 ? "child" : "children"}` : "");
    if ("level" in v) return v.level || "—";
    return JSON.stringify(v);
  }
  if (Array.isArray(v)) return v.join(", ");
  return String(v);
}
const getSlot = (ctx: TripContext, path: string): Slot<any> | null => {
  const [sec, key] = path.split(".");
  return (ctx as any)[sec]?.[key] || null;
};

export default function TripPanel({ open, onClose, context, busy, onAction, onPatch }: Props) {
  const [editing, setEditing] = useState(false);
  const [form, setForm] = useState<any>({});
  useEffect(() => {
    if (!context) return;
    setForm({
      start_date: getSlot(context, "shared.start_date")?.value || "",
      end_date: getSlot(context, "shared.end_date")?.value || "",
      adults: (getSlot(context, "shared.party")?.value || {}).adults ?? 1,
      children: (getSlot(context, "shared.party")?.value || {}).children ?? 0,
      hotel_area: getSlot(context, "hotel.area")?.value || "",
      cabin: getSlot(context, "flight.cabin")?.value || "",
    });
  }, [context]);

  if (!open) return null;
  const dest = context ? getSlot(context, "shared.destination_city") : null;
  const staleCats = context ? Object.entries(context.results || {}).filter(([, v]) => v?.status === "stale").map(([k]) => k) : [];
  const save = async () => {
    if (!context) return;
    const ops: { op: string; path: string; value?: any }[] = [];
    const setIf = (path: string, val: any) => {
      const cur = getSlot(context, path);
      const oldv = cur?.value;
      const cmp = typeof oldv === "object" && oldv && (oldv as any).name ? (oldv as any).name : oldv;
      if (val !== "" && val != null && cmp !== val) ops.push({ op: "set", path, value: val });
    };
    setIf("shared.start_date", form.start_date);
    setIf("shared.end_date", form.end_date);
    const p = getSlot(context, "shared.party")?.value || { adults: 1, children: 0 };
    if (Number(form.adults) !== p.adults || Number(form.children) !== p.children) {
      ops.push({ op: "set", path: "shared.party", value: { ...p, adults: Number(form.adults) || 1, children: Number(form.children) || 0 } });
    }
    setIf("hotel.area", form.hotel_area);
    if (form.cabin) setIf("flight.cabin", form.cabin);
    if (!ops.length) { setEditing(false); return; }
    await onPatch(ops);
    setEditing(false);
  };

  return (
    <div className="fixed inset-0 z-40 bg-black/30 flex justify-center items-end sm:items-center" onClick={onClose}>
      <div className="w-full max-w-[500px] max-h-[85vh] overflow-y-auto rounded-t-3xl sm:rounded-3xl bg-white p-4 shadow-xl safe-bottom" onClick={e => e.stopPropagation()}>
        <div className="flex items-center justify-between mb-3">
          <div>
            <div className="text-base font-bold">Trip details</div>
            <div className="text-xs text-slate-500">{dest ? fmtValue(dest) : "Tell me where you want to go"}{context ? ` · rev ${context.revision}` : ""}</div>
          </div>
          <div className="flex gap-2">
            <button onClick={() => setEditing(v => !v)} className="rounded-lg border border-slate-300 px-2.5 py-1 text-xs font-semibold">{editing ? "Cancel" : "Edit"}</button>
            <button onClick={onClose} aria-label="Close trip details" className="rounded-lg bg-slate-100 px-2.5 py-1 text-xs font-semibold">Close</button>
          </div>
        </div>

        {staleCats.length > 0 && (
          <div className="mb-3 rounded-xl bg-amber-50 border border-amber-200 p-2.5 text-xs text-amber-800 flex items-center justify-between gap-2">
            <span>Out of date: {staleCats.join(", ")}</span>
            <button disabled={busy} onClick={() => onAction({ type: "refresh", categories: staleCats })} className="rounded-lg bg-amber-600 text-white px-2.5 py-1 font-semibold">Refresh all</button>
          </div>
        )}

        {editing && (
          <div className="mb-4 rounded-2xl bg-slate-50 p-3 space-y-2">
            <div className="text-xs font-bold text-slate-700">Edit trip details</div>
            <div className="grid grid-cols-2 gap-2">
              <label className="text-xs text-slate-600">Start date<input type="date" value={form.start_date} onChange={e => setForm({ ...form, start_date: e.target.value })} className="mt-1 w-full rounded-lg border border-slate-300 p-1.5 text-sm" /></label>
              <label className="text-xs text-slate-600">End date<input type="date" value={form.end_date} onChange={e => setForm({ ...form, end_date: e.target.value })} className="mt-1 w-full rounded-lg border border-slate-300 p-1.5 text-sm" /></label>
              <label className="text-xs text-slate-600">Adults<input type="number" min={1} max={9} value={form.adults} onChange={e => setForm({ ...form, adults: e.target.value })} className="mt-1 w-full rounded-lg border border-slate-300 p-1.5 text-sm" /></label>
              <label className="text-xs text-slate-600">Children<input type="number" min={0} max={8} value={form.children} onChange={e => setForm({ ...form, children: e.target.value })} className="mt-1 w-full rounded-lg border border-slate-300 p-1.5 text-sm" /></label>
              <label className="text-xs text-slate-600">Hotel area<input value={form.hotel_area} onChange={e => setForm({ ...form, hotel_area: e.target.value })} className="mt-1 w-full rounded-lg border border-slate-300 p-1.5 text-sm" /></label>
              <label className="text-xs text-slate-600">Cabin<select value={form.cabin} onChange={e => setForm({ ...form, cabin: e.target.value })} className="mt-1 w-full rounded-lg border border-slate-300 p-1.5 text-sm"><option value="">—</option><option value="economy">Economy</option><option value="premium_economy">Premium economy</option><option value="business">Business</option><option value="first">First</option></select></label>
            </div>
            <button disabled={busy} onClick={save} className="w-full rounded-lg bg-brand-600 text-white py-2 text-sm font-semibold disabled:opacity-50">Save changes</button>
          </div>
        )}

        <div className="space-y-3">
          {GROUPS.map(([title, paths]) => {
            const present = paths.map(p => [p, getSlot(context as TripContext, p)] as const).filter(([, s]) => s);
            if (!present.length) return null;
            return <div key={title}>
              <div className="text-[10px] uppercase tracking-wider text-slate-400 font-bold mb-1.5">{title}</div>
              <div className="flex flex-wrap gap-1.5">{present.map(([path, s]) => {
                const prov = s!.provenance;
                const style = prov === "user_stated" ? "bg-white border-slate-200" : prov === "inferred" ? "bg-amber-50 border-amber-200" : "bg-slate-100 border-slate-200";
                const tag = prov === "inferred" ? "Inferred" : prov === "default" ? "Assumed" : null;
                return <span key={path} className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-xs ${style}`}>
                  <span className="text-slate-500">{LABELS[path] || path}:</span><span className="font-medium text-slate-800 max-w-[150px] truncate">{fmtValue(s!)}</span>
                  {tag && <span className="text-[9px] uppercase tracking-wide text-amber-700">{tag}</span>}
                  {prov !== "user_stated" && !s!.confirmed && <button disabled={busy} onClick={() => onAction({ type: "confirm_slot", path })} className="text-[10px] font-semibold text-brand-700 underline">Confirm</button>}
                </span>;
              })}</div>
            </div>;
          })}
          {(!context || Object.values(context.shared || {}).length === 0) && <div className="text-xs text-slate-500">No trip details yet. Start chatting to plan your trip.</div>}
        </div>

        {context && context.selections && Object.values(context.selections).some(v => v && (Array.isArray(v) ? v.length : true)) && (
          <div className="mt-4">
            <div className="text-[10px] uppercase tracking-wider text-slate-400 font-bold mb-1.5">Selected</div>
            <div className="space-y-1.5">{Object.entries(context.selections).flatMap(([cat, val]) => (Array.isArray(val) ? val : val ? [val] : []).map((s: any) => (
              <div key={`${cat}-${s.option_id}`} className="flex justify-between items-center gap-2 rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs">
                <span className="truncate text-slate-700">{s.summary || s.option_id} <span className="text-slate-400">· {cat}</span></span>
                <span className={`shrink-0 rounded-full px-1.5 py-0.5 text-[9px] font-semibold ${s.status === "booked" ? "bg-emerald-100 text-emerald-700" : s.status === "needs_reconfirm" ? "bg-amber-100 text-amber-800" : "bg-slate-200 text-slate-600"}`}>{s.status === "needs_reconfirm" ? "reconfirm" : s.status}</span>
              </div>
            )))}</div>
          </div>
        )}
        {context && context.bookings?.length > 0 && (
          <div className="mt-4">
            <div className="text-[10px] uppercase tracking-wider text-slate-400 font-bold mb-1.5">Bookings (simulated)</div>
            <div className="space-y-1.5">{context.bookings.map((b: any) => (
              <div key={b.booking_id} className="rounded-lg bg-slate-50 px-2.5 py-1.5 text-xs flex justify-between"><span className="font-mono">{b.confirmation_code}</span><span className="capitalize text-slate-600">{b.status.replace("_", " ")}</span></div>
            ))}</div>
          </div>
        )}
      </div>
    </div>
  );
}
