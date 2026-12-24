import Image from 'next/image';
import { PRODUCT, TAGLINE } from '@/lib/brand';
import { seller } from '@/lib/site';
import design from '@/images/design.webp';
import drawing from '@/images/drawing.webp';
import simulation from '@/images/simulation.webp';
import { SiteFrame } from './frame';
import { Prices, StartButton } from './prices';

const QUESTIONS = [
  ['Do I need to know CAD?', 'No. You can work with the chat only. If you know CAD, turn on “Edit by hand” and use sketches, extrudes, fillets, patterns and the feature tree.'],
  ['Can I open my design in SOLIDWORKS, CATIA, Inventor or Fusion?', 'Yes. Export it as STEP or IGES. The other program gets exact solid geometry, but not the list of steps that built it.'],
  ['Can I start from a part I already have?', 'Yes. You can open STEP, IGES and mesh files. The chat can also read drawings, pictures and written briefs.'],
  ['Who owns the designs?', 'You do. We do not sell them, show them to other customers or use them to train AI models.'],
  ['Is the simulation enough to approve a part?', 'No. It helps you compare designs early and find weak places. A qualified engineer must check the design before anyone makes or uses it. AI can make mistakes.'],
];

/** The first page for visitors. Every picture is a real screen of the app. */
export function Landing() {
  const { email } = seller();
  return (
    <SiteFrame>
      <section className="si-hero">
        <h1>{TAGLINE}</h1>
        <p>Say what you need. {PRODUCT} builds a real 3D CAD model that you can change, simulate, draw and export.</p>
        <StartButton />
        <Image src={design} alt={`A gear pump open in ${PRODUCT}, with the parts list on the left and the chat on the right`} priority sizes="(max-width: 1180px) 100vw, 1140px" />
      </section>

      <section className="si-row" id="work">
        <div>
          <h2>Change one thing, and the rest follows</h2>
          <p>Click a face and say what to change: “make the cover 18 mm thick and keep the screws long enough”. The model is built from sizes and rules, so parts that depend on each other change together.</p>
          <p>Every change is a new version. You see what became heavier, bigger or broken, and you can go back.</p>
        </div>
        <ul className="si-facts">
          <li><strong>Clashes</strong> Parts that cut into each other are found after every change.</li>
          <li><strong>Your rules</strong> For example “stay under 2.5 kg”. You are told when a change breaks one.</li>
          <li><strong>Calculations</strong> Bolt stress, beam bending, gear ratios and other sums are written step by step, so you can check them.</li>
        </ul>
      </section>

      <section className="si-row">
        <Image src={simulation} alt="Stress in the housing of the gear pump, with the highest stress and the safety factor beside it" sizes="(max-width: 900px) 100vw, 660px" />
        <div>
          <h2>Find the weak place before you cut metal</h2>
          <p>Test strength, vibration, buckling and heat on the same model. You see the stress on the part, the safety factor and what the study assumes.</p>
        </div>
      </section>

      <section className="si-row">
        <div>
          <h2>Give the workshop what it needs</h2>
          <p>Drawings with dimensions, tolerances and a parts list are made from the model. Save them as PDF, DXF or SVG.</p>
          <p>Export STEP, IGES, STL, 3MF and flat patterns for laser cutting. Each exported 3D file is opened again and compared with your design.</p>
        </div>
        <Image src={drawing} alt="A drawing of the pump housing with four views and dimensions" sizes="(max-width: 900px) 100vw, 660px" />
      </section>

      <section className="si-prices" id="prices">
        <h2>Prices</h2>
        <Prices />
        <p className="si-muted">Prices are in US dollars. Tax is added where the law asks for it. You can cancel at any time and keep the plan until the end of the paid month.</p>
        <p>Do your designs have to stay in your company? {PRODUCT} can run on your own server, with your own AI model.{email && <> Write to <a href={`mailto:${email}`}>{email}</a>.</>}</p>
      </section>

      <section className="si-questions">
        <h2>Questions</h2>
        {QUESTIONS.map(([question, answer]) => <details key={question}><summary>{question}</summary><p>{answer}</p></details>)}
      </section>
    </SiteFrame>
  );
}
