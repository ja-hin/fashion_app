'use client';

import { useState } from 'react';
import { postForm, fmt, ApiError } from '@/lib/client/api';
import { useDialog } from './Dialog';

/** Self-service top-up. */
export default function RechargeView({
  balance,
  onBalance,
}: {
  balance: number;
  onBalance: (b: number) => void;
}) {
  const dialog = useDialog();
  const [amount, setAmount] = useState('50');
  const [flash, setFlash] = useState('');
  const [busy, setBusy] = useState(false);

  async function recharge() {
    const amt = Number(amount || 0);
    if (amt <= 0 || busy) return;
    setBusy(true);
    try {
      const j = await postForm<{ balance: number }>('/api/recharge', { images: amt });
      onBalance(j.balance);
      setFlash(`Added ${amt} credits. New balance: ${fmt(j.balance)}.`);
    } catch (e) {
      await dialog.alert(e instanceof ApiError ? e.message : 'Could not add credits.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="animate-fade-up flex max-w-[880px] flex-wrap gap-[18px]">
      <div className="min-w-[300px] flex-1 rounded-card border border-line bg-surface p-[22px] shadow-card">
        <h3 className="mb-[5px] text-[15px] font-bold">Recharge credits</h3>
        <p className="mb-4 text-[12.5px] leading-[1.5] text-muted">
          Add image credits to your balance.
        </p>

        <div className="mb-3 text-[13px] font-semibold text-muted">
          Current balance: <b className="text-ink">{fmt(balance)}</b> credits
        </div>

        <label className="lbl">Credits to add</label>
        <div className="flex items-end gap-2.5">
          <input
            type="number"
            min={1}
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
          />
          <button
            onClick={recharge}
            disabled={busy}
            className="whitespace-nowrap rounded-[9px] bg-ink px-[18px] py-2.5 text-[13px] font-bold text-surface disabled:opacity-50"
          >
            Add credits
          </button>
        </div>

        {flash && <div className="mt-2.5 text-[12.5px] font-semibold text-green">{flash}</div>}
      </div>
    </div>
  );
}