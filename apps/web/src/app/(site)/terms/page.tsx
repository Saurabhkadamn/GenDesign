import type { Metadata } from 'next';
import Link from 'next/link';
import { LegalPage } from '@/components/site/frame';
import { PRODUCT } from '@/lib/brand';
import { seller } from '@/lib/site';

export const metadata: Metadata = { title: `Terms, ${PRODUCT}` };

export default function Terms() {
  const { name, place, email } = seller();
  return (
    <LegalPage title="Terms of use" date="24 December 2026">
      <p>These terms are an agreement between you and {name || 'the seller'}{place && `, ${place}`} (“we”), who runs {PRODUCT}. By making an account you accept them. If you use {PRODUCT} for a company, you accept them for the company.</p>

      <h2>What you get</h2>
      <p>{PRODUCT} is an online tool that makes and changes 3D designs with the help of AI. Each plan has limits, which are shown on the <Link href="/#prices">price list</Link> and in your settings. We may improve or change parts of the tool. If we remove something important that you pay for, you can cancel and get back the money for the unused days.</p>

      <h2>Your designs are yours</h2>
      <p>You own what you upload and what you make here. You allow us to store and process it only so that the tool works for you. We do not use it to train AI models. Upload only files that you are allowed to use.</p>

      <h2>You must check every design</h2>
      <p>AI can make mistakes, and so can automatic checks. A simulation here is an estimate for comparing designs. It is not an approval, a certificate or engineering advice. <strong>Before anyone makes, sells or uses a part, a qualified person must check it</strong>, including its sizes, material, strength, safety and the laws that apply. You decide what is made, and you are responsible for it.</p>
      <p>Do not rely on {PRODUCT} alone where a failure could hurt people, for example in lifting equipment, pressure vessels, vehicles, aircraft or medical devices.</p>

      <h2>What is not allowed</h2>
      <ul>
        <li>Designing weapons or parts of weapons, or anything that is against the law.</li>
        <li>Breaking into the service, getting around its limits or slowing it down for others.</li>
        <li>Sharing one account between several people, or selling access to it.</li>
      </ul>
      <p>If you do this, we may pause or close the account. We tell you why, unless the law forbids it.</p>

      <h2>Paying and cancelling</h2>
      <p>Paid plans renew every month until you cancel. Payments are handled by Polar (Polar Software, Inc.), which sells the plan to you, adds tax where needed and sends the invoice. You can cancel at any time in your settings. The plan then stays until the end of the paid month. The rules for getting money back are on the <Link href="/refunds">refunds page</Link>.</p>
      <p>AI use that is part of a plan is for one month and does not move to the next month. Extra AI use that you buy stays until it is used, as long as your account exists.</p>
      <p>If we change a price, we tell you by email at least 30 days before, and you can cancel before it starts.</p>

      <h2>When a plan ends</h2>
      <p>You can still open and export your designs. If a workspace without a paid plan is not used for 12 months, we may delete it. We write to you at least 30 days before.</p>

      <h2>If something goes wrong</h2>
      <p>We work to keep the service running and your data safe, but we cannot promise that it never stops or never makes an error. Keep your own copy of important designs. As far as the law allows, we are not responsible for lost profit, lost production or damage from a part that was made without a proper check, and our total responsibility is limited to what you paid us in the 12 months before the problem. Nothing here limits rights that the law gives you and that cannot be changed by an agreement.</p>

      <h2>Law and contact</h2>
      <p>The law of {place || 'the seller’s country'} applies. If you are a consumer, you keep the protection of the law of the country where you live. If we change these terms in an important way, we tell you by email at least 30 days before.</p>
      <p>Questions: {email ? <a href={`mailto:${email}`}>{email}</a> : 'the support address will be here'}.</p>
    </LegalPage>
  );
}
