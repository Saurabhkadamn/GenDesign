import type { Metadata } from 'next';
import { LegalPage } from '@/components/site/frame';
import { PRODUCT } from '@/lib/brand';
import { seller } from '@/lib/site';

export const metadata: Metadata = { title: `Refunds, ${PRODUCT}` };

export default function Refunds() {
  const { email } = seller();
  return (
    <LegalPage title="Refunds" date="24 December 2026">
      <p>Try {PRODUCT} free first. You do not need a card for the trial.</p>
      <ul>
        <li><strong>First payment:</strong> write to us within 14 days and you get all your money back, if you used less than a quarter of the month’s AI use.</li>
        <li><strong>Later months:</strong> you can cancel at any time. The plan stays until the end of the paid month, and that month is not paid back.</li>
        <li><strong>Extra AI use:</strong> we pay back what you have not used, within 14 days after you bought it.</li>
        <li><strong>Our mistake:</strong> if you were charged twice, or the service did not work for you and we could not fix it, you get your money back.</li>
      </ul>
      <p>Write to {email ? <a href={`mailto:${email}`}>{email}</a> : 'the support address, which will be here'} from the email address of your account. Polar sends the money back to the card you paid with. This can take some days, depending on your bank.</p>
      <p>If the law of your country gives you more rights, you keep them.</p>
    </LegalPage>
  );
}
