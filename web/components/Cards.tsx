"use client";
import React from "react";
import { Card, TripContext } from "@/lib/types";

const money = (m?: { amount: number; currency: string } | null) => m ? `$${Number(m.amount).toFixed(0)}` : "—";
const money2 = (m?: { amount: number; currency: string } | null) => m ? `$${Number(m.amount).toFixed(2)}` : "—";

function Badges({ badges }: { badges?: string[] }) {
  if (!badges?.length) return null;
  return <div className="flex flex-wrap gap-1">{badges.map(b => <span key={b} className="rounded-full bg-brand-50 text-brand-700 px-2 py-0.5 text-[10px] font-medium">{b}</span>)}</div>;
}

type Props = {
  card: Card;
  stale?: boolean;
  busy?: boolean;
  onSelect?: (category: string, optionId: string) => void;
  onAction?: (action: any) => void;
};

function SelectBtn({ busy, onClick, selected }: { busy?: boolean; onClick: () => void; selected?: boolean }) {
  return <button disabled={busy} onClick={onClick} className={`shrink-0 rounded-lg px-3 py-1.5 text-xs font-semibold ${selected ? "bg-emerald-100 text-emerald-800" : "bg-brand-600 text-white active:bg-brand-700 disabled:opacity-50"}`}>{selected ? "Selected" : "Select"}</button>;
}

function Header({ card, stale, onAction }: { card: Card; stale?: boolean; onAction?: (a: any) => void }) {
  return (
    <div className="flex items-start justify-between gap-2 mb-2">
      <div className="min-w-0">
        <div className="text-sm font-bold text-slate-900">{cardTitle(card)}</div>
        {card.query_summary && <div className="text-xs text-slate-500 truncate">{card.query_summary}</div>}
      </div>
      <div className="flex items-center gap-1 shrink-0">
        {card.source && card.source !== "mock" && <span className="text-[10px] uppercase tracking-wide text-slate-400">{card.source.replace("_", " ")}</span>}
        {stale && <span className="rounded-full bg-amber-100 text-amber-800 px-2 py-0.5 text-[10px] font-semibold">Needs refresh</span>}
        {stale && card.category && onAction && <button onClick={() => onAction({ type: "refresh", categories: [card.category] })} className="text-[10px] bg-amber-600 text-white rounded-full px-2 py-0.5">Refresh</button>}
      </div>
    </div>
  );
}
function cardTitle(c: Card) {
  switch (c.type) {
    case "flight_card": return "Flight options";
    case "hotel_card": return "Hotels";
    case "transfer_card": return "Airport transfer";
    case "car_card": return "Rental cars";
    case "activity_card": return "Things to do";
    case "itinerary_card": return "Your itinerary";
    case "ground_choice_card": return "Choose how to get around";
    case "booking_card": return c.state === "confirmed" ? "Booking confirmed" : c.state === "quote" ? "Review your quote" : "Booking update";
    default: return "Options";
  }
}

export default function CardRenderer({ card, stale, busy, onSelect, onAction }: Props) {
  const wrap = "rounded-2xl border border-slate-200 bg-white/95 p-3 shadow-sm";
  if (card.type === "flight_card") {
    return <div className={`${wrap} ${stale ? "opacity-60" : ""}`}>
      <Header card={card} stale={stale} onAction={onAction} />
      <div className="space-y-2">{card.options?.slice(0, 5).map(o => (
        <div key={o.option_id} className="rounded-xl bg-slate-50 p-2.5 flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="flex items-center gap-1.5 flex-wrap"><span className="text-sm font-semibold">{o.legs?.[0]?.origin} → {o.legs?.[0]?.destination}</span><Badges badges={o.badges} /></div>
            <div className="text-xs text-slate-600 mt-0.5">{o.legs?.[0]?.segments?.[0]?.carrier_name} {o.legs?.[0]?.segments?.[0]?.flight_number} · {o.legs?.[0]?.stops === 0 ? "Nonstop" : `${o.legs?.[0]?.stops} stop`} · {Math.floor((o.legs?.[0]?.duration_minutes || 0) / 60)}h{(o.legs?.[0]?.duration_minutes || 0) % 60}m</div>
            <div className="text-xs text-slate-500">{o.cabin} · {o.trip_type === "round_trip" ? "round trip" : "one way"}</div>
          </div>
          <div className="text-right shrink-0">
            <div className="text-sm font-bold">{money(o.total_price)}</div>
            <div className="text-[10px] text-slate-500">total · {money(o.price_per_traveler)}/traveler</div>
            <SelectBtn busy={busy || stale} onClick={() => onSelect?.("flight", o.option_id)} />
          </div>
        </div>))}</div>
    </div>;
  }
  if (card.type === "hotel_card") {
    return <div className={`${wrap} ${stale ? "opacity-60" : ""}`}>
      <Header card={card} stale={stale} onAction={onAction} />
      <div className="space-y-2">{card.options?.slice(0, 5).map(o => (
        <div key={o.option_id} className="rounded-xl bg-slate-50 p-2.5 flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="text-sm font-semibold">{o.name}</div>
            <div className="text-xs text-slate-600">{"★".repeat(o.star_rating || 0)} · {o.guest_rating}/10 ({o.review_count}) · {o.area}</div>
            <div className="text-xs text-slate-500">{o.room_type} · {o.nights} night{o.nights === 1 ? "" : "s"} · {o.free_cancellation ? "Free cancellation" : "Non-refundable"}</div>
            <div className="flex flex-wrap gap-1 mt-1">{o.badges?.map((b: string) => <span key={b} className="rounded-full bg-brand-50 text-brand-700 px-2 py-0.5 text-[10px]">{b}</span>)}</div>
          </div>
          <div className="text-right shrink-0">
            <div className="text-sm font-bold">{money(o.price_per_night)}<span className="text-[10px] font-normal text-slate-500">/night</span></div>
            <div className="text-[10px] text-slate-500">{money(o.total_price)} total</div>
            <SelectBtn busy={busy || stale} onClick={() => onSelect?.("hotel", o.option_id)} />
          </div>
        </div>))}</div>
    </div>;
  }
  if (card.type === "transfer_card") {
    return <div className={`${wrap} ${stale ? "opacity-60" : ""}`}>
      <Header card={card} stale={stale} onAction={onAction} />
      <div className="space-y-2">{card.options?.map(o => (
        <div key={o.option_id} className="rounded-xl bg-slate-50 p-2.5 flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="text-sm font-semibold capitalize">{o.vehicle_type.replace("_", " ")} · {o.max_passengers} pax · {o.max_bags} bags</div>
            <div className="text-xs text-slate-600">{o.from?.label} → {o.to?.label}</div>
            <div className="text-xs text-slate-500">{o.pickup_time?.replace("T", " ").slice(0, 16)} · {o.meet_and_greet ? "Meet & greet" : "Shuttle stop"} · {o.provider}</div>
          </div>
          <div className="text-right shrink-0">
            <div className="text-sm font-bold">{money(o.price)}</div>
            <SelectBtn busy={busy || stale} onClick={() => onSelect?.("transfer", o.option_id)} />
          </div>
        </div>))}</div>
    </div>;
  }
  if (card.type === "car_card") {
    return <div className={`${wrap} ${stale ? "opacity-60" : ""}`}>
      <Header card={card} stale={stale} onAction={onAction} />
      {card.notice && <div className="mb-2 rounded-lg bg-brand-50 px-2.5 py-1.5 text-xs text-brand-700">{card.notice}</div>}
      <div className="space-y-2">{card.options?.slice(0, 5).map(o => (
        <div key={o.option_id} className="rounded-xl bg-slate-50 p-2.5 flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="text-sm font-semibold">{o.vendor} · {o.car_class} · {o.model_example}</div>
            <div className="text-xs text-slate-600">{o.seats} seats · {o.bags} bags · {o.transmission} · {o.unlimited_mileage ? "Unlimited mileage" : ""}</div>
            <div className="text-xs text-slate-500">{o.pickup?.label} {o.pickup?.datetime?.slice(0, 16).replace("T", " ")} → {o.dropoff?.datetime?.slice(0, 16).replace("T", " ")}</div>
            {o.young_driver_fee && <div className="text-[10px] text-amber-700">Young driver fee included</div>}
          </div>
          <div className="text-right shrink-0">
            <div className="text-sm font-bold">{money(o.total_price)}</div>
            <div className="text-[10px] text-slate-500">{money(o.price_per_day)}/day</div>
            <SelectBtn busy={busy || stale} onClick={() => onSelect?.("car_rental", o.option_id)} />
          </div>
        </div>))}</div>
    </div>;
  }
  if (card.type === "activity_card") {
    return <div className={`${wrap} ${stale ? "opacity-60" : ""}`}>
      <Header card={card} stale={stale} onAction={onAction} />
      <div className="space-y-2">{card.options?.slice(0, 6).map(o => (
        <div key={o.option_id} className="rounded-xl bg-slate-50 p-2.5 flex items-start justify-between gap-2">
          <div className="min-w-0">
            <div className="text-sm font-semibold">{o.title}</div>
            <div className="text-xs text-slate-600">{o.category} · {Math.floor((o.duration_minutes || 0) / 60)}h{(o.duration_minutes || 0) % 60}m · ★ {o.rating} ({o.review_count})</div>
            <div className="text-xs text-slate-500">{o.location_label} · {o.free_cancellation ? "Free cancellation" : ""}</div>
          </div>
          <div className="text-right shrink-0">
            <div className="text-sm font-bold">{money(o.price)}</div>
            <SelectBtn busy={busy || stale} onClick={() => onSelect?.("activities", o.option_id)} />
          </div>
        </div>))}</div>
    </div>;
  }
  if (card.type === "itinerary_card") {
    return <div className={`${wrap} ${stale ? "opacity-60" : ""}`}>
      <Header card={card} stale={stale} onAction={onAction} />
      <div className="space-y-3">{card.days?.map((d: any) => (
        <div key={d.date} className="border-l-2 border-brand-500 pl-3">
          <div className="text-xs font-bold text-brand-700">{d.date} · {d.title}</div>
          <div className="mt-1 space-y-1">{d.items?.map((it: any, idx: number) => (
            <div key={idx} className="flex gap-2 text-xs text-slate-700"><span className="text-slate-400 w-10 shrink-0">{it.time}</span><span className={`${it.kind === "free" ? "italic text-slate-500" : ""}`}>{it.label}</span></div>
          ))}</div>
        </div>
      ))}</div>
    </div>;
  }
  if (card.type === "ground_choice_card") {
    return <div className={wrap}>
      <Header card={card} stale={stale} onAction={onAction} />
      <div className="text-xs text-slate-600 mb-2">{card.reason}</div>
      <div className="grid grid-cols-1 gap-2">{card.choices?.map((c: any) => (
        <div key={c.choice} className="rounded-xl bg-slate-50 p-2.5">
          <div className="flex justify-between gap-2"><div className="text-sm font-semibold">{c.headline}</div><div className="text-xs font-bold">{money(c.from_price)}+</div></div>
          <div className="text-[11px] text-emerald-700 mt-1">+ {c.pros?.join(" · ")}</div>
          <div className="text-[11px] text-slate-500">− {c.cons?.join(" · ")}</div>
          <div className="flex gap-2 mt-2"><button disabled={busy} onClick={() => onAction?.({ type: "choose_ground", choice: c.choice })} className="rounded-lg bg-brand-600 text-white px-3 py-1 text-xs font-semibold">Choose {c.choice === "car_rental" ? "rental car" : "transfer"}</button></div>
        </div>
      ))}</div>
      <button disabled={busy} onClick={() => onAction?.({ type: "choose_ground", choice: "neither" })} className="mt-2 text-xs text-slate-500 underline">Neither, thanks</button>
    </div>;
  }
  if (card.type === "booking_card") {
    const state = card.state || "quote";
    return <div className={wrap}>
      <div className="flex items-start justify-between mb-2">
        <div><div className="text-sm font-bold">{cardTitle(card)}</div><div className="text-[10px] uppercase tracking-wide text-amber-700">Demo — simulated</div></div>
        {state === "confirmed" && <span className="rounded-full bg-emerald-100 text-emerald-800 px-2 py-0.5 text-[10px] font-semibold">Confirmed</span>}
        {state === "cancelled" && <span className="rounded-full bg-slate-200 text-slate-700 px-2 py-0.5 text-[10px] font-semibold">Cancelled</span>}
        {state === "partially_cancelled" && <span className="rounded-full bg-amber-100 text-amber-800 px-2 py-0.5 text-[10px] font-semibold">Partially cancelled</span>}
      </div>
      <div className="space-y-1.5">{card.items?.map((it: any, i: number) => (
        <div key={i} className="flex justify-between gap-2 text-xs"><span className="text-slate-700 line-through decoration-transparent">{it.title || it.option_id} <span className="text-slate-400">· {it.category}</span></span><span className="font-semibold shrink-0">{money(it.price)}</span></div>
      ))}</div>
      <div className="mt-2 border-t border-slate-200 pt-2 flex justify-between text-sm font-bold"><span>Total (taxes & fees incl.)</span><span>{money2(card.total)}</span></div>
      {state === "quote" && card.expires_at && <div className="text-[10px] text-slate-500 mt-1">Quote expires {new Date(card.expires_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</div>}
      {card.confirmation_code && <div className="mt-1 text-xs text-emerald-800">Confirmation: <span className="font-mono font-bold">{card.confirmation_code}</span></div>}
      <div className="mt-2 flex gap-2">
        {state === "quote" && <><button disabled={busy} onClick={() => onAction?.({ type: "quick_reply", text: "Confirm" })} className="rounded-lg bg-brand-600 text-white px-3 py-1.5 text-xs font-semibold">Confirm booking</button><button disabled={busy} onClick={() => onAction?.({ type: "quick_reply", text: "Cancel my booking" })} className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-600">Cancel</button></>}
        {state === "confirmed" && <button disabled={busy} onClick={() => onAction?.({ type: "quick_reply", text: "Cancel my booking" })} className="rounded-lg border border-slate-300 px-3 py-1.5 text-xs text-slate-600">Cancel booking</button>}
      </div>
      <div className="mt-2 text-[10px] text-amber-700">{card.disclaimer || "Demo only. No real booking or charge is made."}</div>
    </div>;
  }
  return <div className={wrap}><div className="text-xs text-slate-500">Unsupported card: {(card as { type: string }).type}</div></div>;
}
