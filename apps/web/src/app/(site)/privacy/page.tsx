import type { Metadata } from 'next';
import { LegalPage } from '@/components/site/frame';
import { PRODUCT } from '@/lib/brand';
import { seller } from '@/lib/site';

export const metadata: Metadata = { title: `Privacy, ${PRODUCT}` };

export default function Privacy() {
  const { name, place, email } = seller();
  const contact = email ? <a href={`mailto:${email}`}>{email}</a> : 'the support address, which will be here';
  return (
    <LegalPage title="Privacy" date="24 December 2026">
      <p>{name || 'The seller'}{place && `, ${place}`}, is responsible for your data in {PRODUCT}. This page says what we keep, why, and who else sees it.</p>

      <h2>What we keep</h2>
      <ul>
        <li><strong>Your account:</strong> email address, name, company name and a protected form of your password. We need them to sign you in.</li>
        <li><strong>Your work:</strong> projects, chat messages, uploaded files, designs, drawings and their history. We need them so that you can continue your work.</li>
        <li><strong>Your use:</strong> how much AI and CAD work your workspace used, and when. We need it for the limits of your plan.</li>
        <li><strong>Your plan:</strong> which plan you have and whether it is paid. We never see or keep your card number.</li>
        <li><strong>Technical records:</strong> short records of errors and visits, to keep the service working and safe.</li>
      </ul>
      <p>We do not sell your data. We do not show adverts. We do not use your designs or messages to train AI models.</p>

      <h2>Who helps us run the service</h2>
      <ul>
        <li><strong>Supabase</strong> stores the database and your files, in Mumbai, India.</li>
        <li><strong>Vercel</strong> runs the website and the CAD engine, and counts page visits without cookies.</li>
        <li><strong>The AI provider</strong> receives your message and the parts of your design and files that are needed to answer it. Do not write secrets in the chat that the AI does not need. Ask us which provider we use now and what it does with the data.</li>
        <li><strong>Polar</strong> takes the payment. It receives your email address and what you enter on its payment page.</li>
        <li><strong>Our email service</strong> receives your email address to send you codes and notices.</li>
      </ul>
      <p>These companies may work with data outside your country. We give them only what they need for their task.</p>
      <p>People in your workspace see its projects. Our administrators can see your account and your use, and open a design only to solve a problem you report or a problem with safety.</p>

      <h2>Cookies</h2>
      <p>We use only cookies that keep you signed in, and we remember your choice of light or dark colours in your browser. There are no advertising or tracking cookies, so there is no cookie question.</p>

      <h2>How long we keep it</h2>
      <p>Your data stays as long as you have an account. When you delete a project, its designs, chat and files are removed at once. You can delete your whole account in your settings. Backup copies are removed within 8 days after that. We keep the counts of AI use, without your name or company. Payment records stay with Polar as long as tax law asks for it.</p>

      <h2>Your rights</h2>
      <p>You can ask us for a copy of your data, and ask us to correct or delete it. Write to {contact}. We answer within 30 days. You can also complain to the data protection office of your country.</p>

      <h2>Safety</h2>
      <p>Connections are encrypted, files are private, and every request is checked against your workspace. If data is ever lost or stolen, we tell the people concerned without delay.</p>
    </LegalPage>
  );
}
