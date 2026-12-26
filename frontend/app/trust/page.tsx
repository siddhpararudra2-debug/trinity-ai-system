import type { Metadata } from 'next';
import TrustClient from './TrustClient';

export const metadata: Metadata = {
  title: 'Trust',
  description:
    'Privacy, terms, refund and cancellation, and design ownership — the deployment policy copy, each marked DRAFT pending lawyer review.',
};

export default function TrustPage() {
  return <TrustClient />;
}
