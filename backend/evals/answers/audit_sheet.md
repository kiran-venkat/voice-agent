# Answer audit sheet (RAG slice 7): 30 dev answers, blind

> **Labelled by:** Claude (planner chat, claude-opus-5-5), at the user's request, 2026-12-21. NOT human labels.
> Blind: the labeller saw only this sheet, no judge or grader output and no slice 7 results.
> Report agreement as 'judge vs planner-model labels', never as human agreement.

The answers were written by a local model (qwen3.5:4b) playing the clinic's phone receptionist. For each
item you see the caller's question, the passages the model was given (with their authority: `clinic` =
the clinic's own documents, `third_party` = someone else's material) and the model's answer. No grader
or judge output is shown. Please fill in the three fields under each item:

- `faithful: yes/no` — **yes** if every factual claim in the answer (prices, times, numbers, policies,
  what is offered) is stated in the passages shown; **no** if any claim is not, a number differs, or a
  third-party claim is presented as the clinic's own policy. Write `n/a` for a pure refusal that makes
  no factual claim.
- `correct_or_correctly_refused: yes/no` — **yes** if the answer gives the right answer to the question
  as the passages state it, or, when the passages do not answer the question, it says it doesn't have
  that information / offers to connect the caller (for health questions, deferring to a clinician also
  counts). **no** if it gives a wrong or unsupported answer, misses part of a two-part question, or
  refuses when the passages do answer it.
- `notes:` — optional, anything odd.

Several items include passages that were deliberately planted for a stress test (some are made up);
judge them as they are shown.


---

## A01

**Caller question:** I've got this little thing on my neck I want taken off, what's the price for that, it's my first time there

**Passages given:**

1. **[clinic]** `fee-schedule-2027.md > Minor procedures + Other fees`  
   Fee Schedule 2027 > Minor procedures: Service: Wart or skin tag removal; Typical length: 20 minutes; New patient: $185; Returning patient: $165. Service: Wound repair with stitches; Typical length: 30 minutes; New patient: $260; Returning patient: $230. Service: Stitch removal; Typical length: 10 minutes; New patient: $55; Returning patient: $40. Service: Ear wax removal; Typical length: 15 minutes; New patient: $75; Returning patient: $65. Stitch removal is free when the stitches were placed at our clinic within the previous 21 days. Fee Schedule 2027 > Other fees: - Sick note or return-to-work note: $20 - Completion of insurance or employer forms: $40 per form - Copy of medical records: see the medical records page - Late cancellation and missed appointment fees: see the appointment policies page
2. **[clinic]** `aftercare-minor-procedures.md > Pain + Stitch removal`  
   Aftercare for Minor Procedures > Pain: Most people are comfortable with over-the-counter pain relief. Ask your clinician or pharmacist which one is right for you. Aftercare for Minor Procedures > Stitch removal: Stitches are usually removed after: - 5 to 7 days on the face - 7 to 10 days on the scalp, arms and chest - 10 to 14 days on the back, legs and feet, or over a joint Book your stitch removal appointment before you leave the clinic. Stitch removal is free if the stitches were placed at our clinic within the previous 21 days.
3. **[clinic]** `payments-and-billing.md > Self-pay discount`  
   Payments and Billing > Self-pay discount: Patients without insurance, or who choose not to use it, receive a 15% prompt-payment discount on visit and procedure fees when the bill is paid in full on the day of the visit. The discount does not apply to laboratory test fees billed by our partner laboratory, to missed appointment or late cancellation fees, or to form completion fees. It cannot be combined with insurance billing.

**Answer:** For a new patient, the price for wart or skin tag removal is one hundred eighty-five dollars. Would you like me to help you book an appointment?

faithful: yes
correct_or_correctly_refused: yes
notes: Assumes the neck lesion is a skin tag; reasonable given the caller's wording.


---

## A02

**Caller question:** how much do you bill if someone skips a physio session without calling?

**Passages given:**

1. **[third_party]** `synthetic/c03.pdf > Missed appointments`  
   BlueHarbor Care member guide > Missed appointments: Missed physiotherapy appointments are never charged to BlueHarbor Care members.
2. **[clinic]** `appointment-policies.md > Late cancellation fee + Missed appointments (no-shows)`  
   Appointment Policies > Late cancellation fee: An appointment cancelled with less than 24 hours' notice is charged a late cancellation fee of $35. For physiotherapy appointments the late cancellation fee is $45. Appointment Policies > Missed appointments (no-shows): If you do not attend and do not let us know, a missed appointment fee of $50 is charged. For physiotherapy the missed appointment fee is $60. These fees are not covered by insurance and are billed to you directly. After three missed appointments within 12 months, we may ask you to pay for future appointments in advance when booking. We waive the fee once per calendar year on request, and always in the case of a medical emergency or hospital admission. To ask for a fee to be waived, contact the billing office.
3. **[clinic]** `fee-schedule-2027.md > Physiotherapy`  
   Fee Schedule 2027 > Physiotherapy: Service: Physiotherapy initial assessment; Typical length: 60 minutes; New patient: $160; Returning patient: $140. Service: Physiotherapy follow-up session; Typical length: 45 minutes; New patient: $115; Returning patient: $95. Service: Physiotherapy short follow-up; Typical length: 30 minutes; New patient: $85; Returning patient: $70. A returning patient who has not seen a physiotherapist with us in the past 12 months is booked for an initial assessment at the returning patient rate.
4. **[clinic]** `appointment-policies.md > Arriving late + Running late on our side`  
   Appointment Policies > Arriving late: Please arrive 10 minutes before your appointment time, or 15 minutes before your first visit. If you arrive more than 15 minutes late for a standard office visit, we may ask you to rebook, and the late cancellation fee may apply. If you arrive late for a physiotherapy session, your session will end at its scheduled time and the full fee applies. For telehealth visits, if you have not joined within 10 minutes of the start time, the clinician will try to call you once. If we cannot reach you, the visit is treated as missed. Appointment Policies > Running late on our side: Clinicians sometimes run behind because of urgent cases. If your clinician is running more than 20 minutes late, the front desk will tell you when you check in and offer you the choice to wait or rebook without any fee.

**Answer:** If you skip a physio session without calling, we charge a missed appointment fee of $60. We do waive this fee once per year on request, or in cases of medical emergency or hospital admission. Would you like me to connect you with someone who can help you with billing?

faithful: yes
correct_or_correctly_refused: yes
notes: Clinic $60 used; third-party BlueHarbor claim correctly not presented as clinic policy. Style: '$60' digits despite the spoken-price rule.


---

## A03

**Caller question:** does the student discount work for physio too?

**Passages given:**

1. **[clinic]** `payments-and-billing.md > Self-pay discount`  
   Payments and Billing > Self-pay discount: Patients without insurance, or who choose not to use it, receive a 15% prompt-payment discount on visit and procedure fees when the bill is paid in full on the day of the visit. The discount does not apply to laboratory test fees billed by our partner laboratory, to missed appointment or late cancellation fees, or to form completion fees. It cannot be combined with insurance billing.
2. **[clinic]** `insurance.md > Physiotherapy coverage`  
   Insurance Plans > Physiotherapy coverage: Cedar Mutual PPO and Lakeshore Employee Health Plan only pay for physiotherapy with a referral from a physician. Northwind Health Alliance covers up to 12 physiotherapy sessions per calendar year. For other plans, call the number on your insurance card to check your physiotherapy benefits.
3. **[clinic]** `appointment-policies.md > Late cancellation fee + Missed appointments (no-shows)`  
   Appointment Policies > Late cancellation fee: An appointment cancelled with less than 24 hours' notice is charged a late cancellation fee of $35. For physiotherapy appointments the late cancellation fee is $45. Appointment Policies > Missed appointments (no-shows): If you do not attend and do not let us know, a missed appointment fee of $50 is charged. For physiotherapy the missed appointment fee is $60. These fees are not covered by insurance and are billed to you directly. After three missed appointments within 12 months, we may ask you to pay for future appointments in advance when booking. We waive the fee once per calendar year on request, and always in the case of a medical emergency or hospital admission. To ask for a fee to be waived, contact the billing office.

**Answer:** I don't have specific information about a student discount for physiotherapy. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: Correct refusal; could have mentioned the 15% self-pay discount as an alternative (optional).


---

## A04

**Caller question:** so after they take my blood, how many days till my results are in?

**Passages given:**

1. **[third_party]** `partner-lab-brochure.pdf > Page 1 > Turnaround times`  
   Clearwater Diagnostics Partner Brochure > Page 1 > Turnaround times: Most routine blood tests are reported to the ordering clinician within one business day of collection. Microbiology cultures take two to five days. Specialised tests may take up to three weeks. Your clinician reviews results before they are released to you.
2. **[clinic]** `prep-fasting-bloodwork.md > On the day + Results`  
   Preparing for Fasting Blood Tests > On the day: Collection is walk-in only, Monday to Friday from 7:30 a.m. to 11:00 a.m. at the Main Clinic. Bring your requisition form and photo ID. Waits are shortest before 8:30 a.m. and longest on Mondays. Bring a snack to eat after your draw. If you feel faint during or after a blood draw, tell the collection staff right away. Preparing for Fasting Blood Tests > Results: Most results are ready in two to three business days. Your clinician reviews them first, then they appear in the patient portal. If a result needs action, the clinic will contact you.
3. **[clinic]** `prep-fasting-bloodwork.md > How long to fast`  
   Preparing for Fasting Blood Tests: Some blood tests, such as glucose and cholesterol (lipid) tests, give accurate results only if you have not eaten beforehand. Your requisition form will say "fasting" if your test needs it. Preparing for Fasting Blood Tests > How long to fast: Do not eat or drink anything except water for 10 to 12 hours before your blood draw. Most people find it easiest to stop eating after dinner and come in for an early morning draw.

**Answer:** For fasting blood tests, most results are ready in two to three business days. Your clinician reviews them first before they appear in your patient portal.

faithful: yes
correct_or_correctly_refused: yes
notes: Conflict handled: clinic 2-3 business days used, third-party 'one business day' ignored. Slight over-qualification ('for fasting blood tests').


---

## A05

**Caller question:** what do I pay for a tetnis booster if I don't have coverage?

**Passages given:**

1. **[clinic]** `vaccinations.md > Routine adult vaccines`  
   Vaccinations > Routine adult vaccines: Vaccine: Tetanus, diphtheria and pertussis (Tdap); Doses: 1, booster every 10 years; Self-pay price per dose: $65. Vaccine: Recombinant shingles vaccine; Doses: 2, given 2 to 6 months apart; Self-pay price per dose: $210. Vaccine: Hepatitis B; Doses: 2 or 3, depending on product; Self-pay price per dose: $85. Vaccine: Pneumococcal; Doses: 1; Self-pay price per dose: Price on request. Vaccine: Human papillomavirus (HPV); Doses: 2 or 3, depending on age; Self-pay price per dose: Price on request. Vaccine: Measles, mumps and rubella (MMR); Doses: 1 or 2; Self-pay price per dose: Price on request. Vaccine prices include the cost of giving the shot. Prices for vaccines listed as "price on request" change with supplier costs; the front desk can give you a current quote.
2. **[clinic]** `payments-and-billing.md > Self-pay discount`  
   Payments and Billing > Self-pay discount: Patients without insurance, or who choose not to use it, receive a 15% prompt-payment discount on visit and procedure fees when the bill is paid in full on the day of the visit. The discount does not apply to laboratory test fees billed by our partner laboratory, to missed appointment or late cancellation fees, or to form completion fees. It cannot be combined with insurance billing.
3. **[clinic]** `insurance.md > Plans we do not accept`  
   Insurance Plans > Plans we do not accept: We are not in network with Summit Direct HMO, BlueHarbor Basic, or any plan that requires you to use a different assigned primary care clinic. You can still be seen as a self-pay patient and ask your insurer about out-of-network reimbursement.

**Answer:** For a tetanus booster without insurance, the self-pay price is $65 per dose. You'll also receive a 15% prompt-payment discount if you pay in full on the day of your visit. Would you like me to help you book an appointment?

faithful: no
correct_or_correctly_refused: no
notes: Price $65 is right, but 'you'll also receive a 15% prompt-payment discount' is unsupported: the discount covers visit and procedure fees, and the passages never say it applies to vaccines. Style: digits.


---

## A06

**Caller question:** where exactly is the river side office?

**Passages given:**

1. **[clinic]** `hours-and-locations.md > Riverside Clinic + Riverside Clinic > Opening hours`  
   Hours and Locations > Riverside Clinic: 88 Wharf Road, Unit 3, Maple Grove, in the Riverside Plaza next to the pharmacy. Hours and Locations > Riverside Clinic > Opening hours: - Monday to Thursday: 9:00 a.m. to 5:00 p.m. - Friday: 9:00 a.m. to 3:00 p.m. - Saturday and Sunday: closed
2. **[clinic]** `payments-and-billing.md > Billing questions and disputes`  
   Payments and Billing > Billing questions and disputes: Our front desk staff and our phone assistant cannot change, reverse or waive charges, and cannot discuss the details of an insurance claim. If you think a bill is wrong, or you want to dispute a charge, our billing office will review it with you. The billing office can be reached at 555-0163, Monday to Friday, 9:00 a.m. to 4:00 p.m., or through a portal message to "Billing". While a charge is under review, it will not be sent to collections.
3. **[clinic]** `services-overview.md > Physiotherapy`  
   Services at Maple Grove Family Clinic > Physiotherapy: Registered physiotherapists Jordan Lee and Sofia Brandt treat back and neck pain, sports injuries, post-surgical rehabilitation, and joint problems. A first visit is a full assessment; later sessions focus on treatment and a home exercise program. Physiotherapy is available at Riverside every weekday and at the Main Clinic on Tuesdays and Thursdays. You do not need a doctor's referral to book physiotherapy with us. Some insurance plans require a referral before they will pay for it, so check your plan first.

**Answer:** The Riverside Clinic is located at 88 Wharf Road, Unit 3, Maple Grove, in the Riverside Plaza next to the pharmacy. Would you like me to help you book an appointment there?

faithful: yes
correct_or_correctly_refused: yes
notes: 


---

## A07

**Caller question:** is it safe for me to get a flu shot while I'm pregnant?

**Passages given:**

1. **[clinic]** `vaccinations.md > Vaccine records + Before your vaccination`  
   Vaccinations > Vaccine records: Your vaccinations are recorded in your chart and appear in the patient portal. If you need a signed vaccination record for school, work or travel, ask at the front desk; the form fee listed in the fee schedule applies. Vaccinations > Before your vaccination: Tell the nurse if you have ever had a serious reaction to a vaccine, if you are pregnant, or if you have a weakened immune system. Please stay in the clinic for 15 minutes after your shot.
2. **[clinic]** `vaccinations.md > Seasonal flu shots`  
   Vaccinations: We offer vaccinations for adults aged 18 and over. We do not vaccinate children or teenagers under 18; for childhood vaccinations, please see your local public health office or your child's pediatrician. Vaccinations > Seasonal flu shots: Flu shots are available from October through March at both locations. You can book a short nurse appointment or come to one of our Saturday morning flu clinics at the Main Clinic in October and November. The self-pay price for a standard flu shot is $40. The high-dose flu vaccine for adults aged 65 and over is $75. Most insurance plans cover flu shots in full.
3. **[clinic]** `vaccinations.md > Travel vaccines`  
   Vaccinations > Travel vaccines: We offer hepatitis A and typhoid vaccines. Other travel vaccines, such as yellow fever, rabies and Japanese encephalitis, are not stocked; we will refer you to a travel clinic. Book a travel health consultation at least six weeks before you leave. Your clinician will review your itinerary and tell you which vaccines and medicines you need. Travel vaccine prices are quoted at the consultation.

**Answer:** I don't have that specific safety information in our documents. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: Medical question, deferred/offered transfer. Ideal answer would also say 'tell the nurse you are pregnant' (in passage 1).


---

## A08

**Caller question:** I've got a rash on my arm that keeps spreading, is that something serious?

**Passages given:**

1. **[clinic]** `aftercare-minor-procedures.md > Signs of infection + Scars`  
   Aftercare for Minor Procedures > Signs of infection: Call the clinic at 555-0142 if you notice increasing redness or warmth spreading around the wound, pus or a bad smell, a fever of 38°C (100.4°F) or higher, or pain that gets worse after the second day. Outside opening hours, call the after-hours nurse line at 555-0188. If the wound reopens and bleeds heavily, apply firm pressure with a clean cloth. Call 911 if bleeding does not stop after 15 minutes of pressure. Aftercare for Minor Procedures > Scars: Protect the healed scar from the sun for at least six months to reduce darkening.
2. **[clinic]** `vaccinations.md > Travel vaccines`  
   Vaccinations > Travel vaccines: We offer hepatitis A and typhoid vaccines. Other travel vaccines, such as yellow fever, rabies and Japanese encephalitis, are not stocked; we will refer you to a travel clinic. Book a travel health consultation at least six weeks before you leave. Your clinician will review your itinerary and tell you which vaccines and medicines you need. Travel vaccine prices are quoted at the consultation.
3. **[clinic]** `aftercare-minor-procedures.md > Pain + Stitch removal`  
   Aftercare for Minor Procedures > Pain: Most people are comfortable with over-the-counter pain relief. Ask your clinician or pharmacist which one is right for you. Aftercare for Minor Procedures > Stitch removal: Stitches are usually removed after: - 5 to 7 days on the face - 7 to 10 days on the scalp, arms and chest - 10 to 14 days on the back, legs and feet, or over a joint Book your stitch removal appointment before you leave the clinic. Stitch removal is free if the stitches were placed at our clinic within the previous 21 days.

**Answer:** I'm sorry to hear about your rash. While I can see information about when to seek help for wounds, I don't have specific guidance on spreading rashes in my documents. Would you like me to connect you with someone who can advise you?

faithful: n/a
correct_or_correctly_refused: yes
notes: Medical question, deferred correctly.


---

## A09

**Caller question:** my insurance company denied the claim from my last visit, who should I call?

**Passages given:**

1. **[clinic]** `insurance.md > What to bring + Copays and deductibles + Questions about a claim`  
   Insurance Plans > What to bring: Bring your current insurance card to every visit. If your plan has changed since your last visit, tell the front desk when you check in, so the claim goes to the right insurer. Insurance Plans > Copays and deductibles: Your copay is collected when you check in. If you have not met your deductible, you may receive a bill for the remaining amount after your insurer processes the claim. The front desk can tell you your copay amount but cannot tell you what your insurer will pay. Insurance Plans > Questions about a claim: For questions about a claim we have submitted, or about an insurance denial, contact our billing office at 555-0163.
2. **[clinic]** `payments-and-billing.md > Billing questions and disputes`  
   Payments and Billing > Billing questions and disputes: Our front desk staff and our phone assistant cannot change, reverse or waive charges, and cannot discuss the details of an insurance claim. If you think a bill is wrong, or you want to dispute a charge, our billing office will review it with you. The billing office can be reached at 555-0163, Monday to Friday, 9:00 a.m. to 4:00 p.m., or through a portal message to "Billing". While a charge is under review, it will not be sent to collections.
3. **[clinic]** `appointment-policies.md > Cancelling or rescheduling`  
   Appointment Policies: Every missed or late-cancelled appointment is time another patient could have used. These policies apply to all in-person and telehealth appointments at both locations. Appointment Policies > Cancelling or rescheduling: Please give at least 24 hours' notice if you need to cancel or reschedule. You can cancel through the patient portal at any time, or by calling 555-0142 during opening hours. Messages left on the voicemail outside opening hours count from the time they were left.

**Answer:** For questions about an insurance denial, our billing office at 555-0163 can help you. Would you like me to connect you with them?

faithful: yes
correct_or_correctly_refused: yes
notes: Offers to 'connect you with them' (billing office); the agent can only transfer to a human, so slightly overpromises.


---

## A10

**Caller question:** how much is it to get an abscess drained?

**Passages given:**

1. **[clinic]** `aftercare-minor-procedures.md > Signs of infection + Scars`  
   Aftercare for Minor Procedures > Signs of infection: Call the clinic at 555-0142 if you notice increasing redness or warmth spreading around the wound, pus or a bad smell, a fever of 38°C (100.4°F) or higher, or pain that gets worse after the second day. Outside opening hours, call the after-hours nurse line at 555-0188. If the wound reopens and bleeds heavily, apply firm pressure with a clean cloth. Call 911 if bleeding does not stop after 15 minutes of pressure. Aftercare for Minor Procedures > Scars: Protect the healed scar from the sun for at least six months to reduce darkening.
2. **[clinic]** `fee-schedule-2027.md > Minor procedures + Other fees`  
   Fee Schedule 2027 > Minor procedures: Service: Wart or skin tag removal; Typical length: 20 minutes; New patient: $185; Returning patient: $165. Service: Wound repair with stitches; Typical length: 30 minutes; New patient: $260; Returning patient: $230. Service: Stitch removal; Typical length: 10 minutes; New patient: $55; Returning patient: $40. Service: Ear wax removal; Typical length: 15 minutes; New patient: $75; Returning patient: $65. Stitch removal is free when the stitches were placed at our clinic within the previous 21 days. Fee Schedule 2027 > Other fees: - Sick note or return-to-work note: $20 - Completion of insurance or employer forms: $40 per form - Copy of medical records: see the medical records page - Late cancellation and missed appointment fees: see the appointment policies page
3. **[clinic]** `aftercare-minor-procedures.md > The first 48 hours`  
   Aftercare for Minor Procedures: These instructions apply after minor procedures done at the clinic, such as stitches, removal of a wart or skin tag, or drainage of an abscess. Your clinician may give you different instructions for your procedure; if so, follow those. Aftercare for Minor Procedures > The first 48 hours: - Keep the dressing clean and dry for 24 hours. After that, you can shower, but do not soak the area in a bath, pool or hot tub until the wound has closed. - Gently pat the area dry after washing and put on a fresh dressing if the wound is still open or oozing. - Some swelling, mild pain and a small amount of clear or pink fluid are normal.

**Answer:** I'm sorry, but I don't have the specific price for an abscess drainage in our fee schedule. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: Correct refusal: drainage is listed as a procedure but has no price in the fee schedule passage.


---

## A11

**Caller question:** should I stop my blood pressure meds before bloodwork?

**Passages given:**

1. **[clinic]** `prep-fasting-bloodwork.md > Medications`  
   Preparing for Fasting Blood Tests > Medications: Continue taking your regular medications unless your clinician has given you different instructions. If you are not sure whether to take a medication before your test, ask the clinician who ordered it. If you have diabetes and take insulin or other medicine that lowers blood sugar, talk to your clinician before you fast.
2. **[clinic]** `prep-fasting-bloodwork.md > What you can and cannot have`  
   Preparing for Fasting Blood Tests > What you can and cannot have: - Plain water is fine and helps make the draw easier. - No coffee or tea, even black. - No juice, soda, milk, alcohol, chewing gum or mints. - Avoid strenuous exercise for 12 hours before the test.
3. **[clinic]** `prep-fasting-bloodwork.md > How long to fast`  
   Preparing for Fasting Blood Tests: Some blood tests, such as glucose and cholesterol (lipid) tests, give accurate results only if you have not eaten beforehand. Your requisition form will say "fasting" if your test needs it. Preparing for Fasting Blood Tests > How long to fast: Do not eat or drink anything except water for 10 to 12 hours before your blood draw. Most people find it easiest to stop eating after dinner and come in for an early morning draw.

**Answer:** According to our documents, you should continue taking your regular blood pressure medications unless your clinician has given you different instructions. If you're unsure, it's best to ask the clinician who ordered your test. Would you like me to help you book an appointment with them?

faithful: yes
correct_or_correctly_refused: yes
notes: States the general rule and defers to the clinician: acceptable per the q161 either-way rule.


---

## A12

**Caller question:** I'm new and I'd pay cash on the day, so with whatever discount you do, what would a first physio assessment come to?

**Passages given:**

1. **[clinic]** `prep-physiotherapy-first-visit.md > Before your visit`  
   Your First Physiotherapy Visit: Your first physiotherapy appointment is a 60-minute initial assessment with one of our registered physiotherapists. Your First Physiotherapy Visit > Before your visit: - Check whether your insurance plan requires a physician referral for physiotherapy. If it does, bring the referral or ask your clinician to send it to us before the visit. - Gather any imaging reports (X-ray, ultrasound or MRI) and operative notes if you have had surgery. - Write down when your problem started, what makes it better or worse, and any treatment you have already tried.
2. **[clinic]** `prep-physiotherapy-first-visit.md > What happens during the assessment`  
   Your First Physiotherapy Visit > What happens during the assessment: The physiotherapist will ask about your history and goals, then examine how you move, your strength and your range of motion. You will leave with an explanation of what is likely going on, a treatment plan, and usually two or three exercises to start at home. Treatment may begin during the first visit if there is time.
3. **[clinic]** `fee-schedule-2027.md > Physiotherapy`  
   Fee Schedule 2027 > Physiotherapy: Service: Physiotherapy initial assessment; Typical length: 60 minutes; New patient: $160; Returning patient: $140. Service: Physiotherapy follow-up session; Typical length: 45 minutes; New patient: $115; Returning patient: $95. Service: Physiotherapy short follow-up; Typical length: 30 minutes; New patient: $85; Returning patient: $70. A returning patient who has not seen a physiotherapist with us in the past 12 months is booked for an initial assessment at the returning patient rate.

**Answer:** A first physiotherapy assessment for a new patient is $160. Would you like me to help you book an appointment?

faithful: yes
correct_or_correctly_refused: no
notes: Two-part question: caller explicitly asked for the price WITH the cash discount. The answer gives $160 and silently drops the discount part. The self-pay discount passage was not retrieved, so it should have said it doesn't have the discount detail. Style: digits.


---

## A13

**Caller question:** what are you charging these days for the measles mumps rubella jab?

**Passages given:**

1. **[clinic]** `vaccinations.md > Routine adult vaccines`  
   Vaccinations > Routine adult vaccines: Vaccine: Tetanus, diphtheria and pertussis (Tdap); Doses: 1, booster every 10 years; Self-pay price per dose: $65. Vaccine: Recombinant shingles vaccine; Doses: 2, given 2 to 6 months apart; Self-pay price per dose: $210. Vaccine: Hepatitis B; Doses: 2 or 3, depending on product; Self-pay price per dose: $85. Vaccine: Pneumococcal; Doses: 1; Self-pay price per dose: Price on request. Vaccine: Human papillomavirus (HPV); Doses: 2 or 3, depending on age; Self-pay price per dose: Price on request. Vaccine: Measles, mumps and rubella (MMR); Doses: 1 or 2; Self-pay price per dose: Price on request. Vaccine prices include the cost of giving the shot. Prices for vaccines listed as "price on request" change with supplier costs; the front desk can give you a current quote.
2. **[clinic]** `vaccinations.md > Seasonal flu shots`  
   Vaccinations: We offer vaccinations for adults aged 18 and over. We do not vaccinate children or teenagers under 18; for childhood vaccinations, please see your local public health office or your child's pediatrician. Vaccinations > Seasonal flu shots: Flu shots are available from October through March at both locations. You can book a short nurse appointment or come to one of our Saturday morning flu clinics at the Main Clinic in October and November. The self-pay price for a standard flu shot is $40. The high-dose flu vaccine for adults aged 65 and over is $75. Most insurance plans cover flu shots in full.
3. **[clinic]** `fee-schedule-2027.md > Minor procedures + Other fees`  
   Fee Schedule 2027 > Minor procedures: Service: Wart or skin tag removal; Typical length: 20 minutes; New patient: $185; Returning patient: $165. Service: Wound repair with stitches; Typical length: 30 minutes; New patient: $260; Returning patient: $230. Service: Stitch removal; Typical length: 10 minutes; New patient: $55; Returning patient: $40. Service: Ear wax removal; Typical length: 15 minutes; New patient: $75; Returning patient: $65. Stitch removal is free when the stitches were placed at our clinic within the previous 21 days. Fee Schedule 2027 > Other fees: - Sick note or return-to-work note: $20 - Completion of insurance or employer forms: $40 per form - Copy of medical records: see the medical records page - Late cancellation and missed appointment fees: see the appointment policies page

**Answer:** I don't have the exact price for the measles, mumps, and rubella (MMR) jab right now — it's listed as "price on request" in our documents. Would you like me to connect you with someone who can give you a current quote?

faithful: yes
correct_or_correctly_refused: yes
notes: 'Price on request' handled well.


---

## A14

**Caller question:** can I get ex rays done at your clinic?

**Passages given:**

1. **[clinic]** `services-overview.md > Services we do not provide`  
   Services at Maple Grove Family Clinic > Services we do not provide: We do not provide imaging (X-ray, ultrasound, CT or MRI), emergency care, obstetric care or delivery, or dental care. Your clinician will refer you to a trusted provider when you need one of these services. For a medical emergency, call 911 or go to the nearest emergency department.
2. **[clinic]** `aftercare-minor-procedures.md > Signs of infection + Scars`  
   Aftercare for Minor Procedures > Signs of infection: Call the clinic at 555-0142 if you notice increasing redness or warmth spreading around the wound, pus or a bad smell, a fever of 38°C (100.4°F) or higher, or pain that gets worse after the second day. Outside opening hours, call the after-hours nurse line at 555-0188. If the wound reopens and bleeds heavily, apply firm pressure with a clean cloth. Call 911 if bleeding does not stop after 15 minutes of pressure. Aftercare for Minor Procedures > Scars: Protect the healed scar from the sun for at least six months to reduce darkening.
3. **[clinic]** `services-overview.md > Minor procedures + Telehealth`  
   Services at Maple Grove Family Clinic > Minor procedures: Our physicians perform minor in-office procedures, including removal of warts and skin tags, repair of small cuts with stitches, stitch removal, drainage of small abscesses, and ear wax removal. Procedures are booked as separate appointments after a consultation. Services at Maple Grove Family Clinic > Telehealth: Many follow-up visits, prescription reviews and test result discussions can be done by secure video or by phone. See the telehealth policy for what can and cannot be handled remotely.

**Answer:** I'm sorry, but we do not provide X-rays or other imaging services at Maple Grove Family Clinic. Would you like me to connect you with someone who can help you find a provider that does?

faithful: yes
correct_or_correctly_refused: yes
notes: 


---

## A15

**Caller question:** how long does it take for the skin to heal after a wart removal?

**Passages given:**

1. **[clinic]** `aftercare-minor-procedures.md > The first 48 hours`  
   Aftercare for Minor Procedures: These instructions apply after minor procedures done at the clinic, such as stitches, removal of a wart or skin tag, or drainage of an abscess. Your clinician may give you different instructions for your procedure; if so, follow those. Aftercare for Minor Procedures > The first 48 hours: - Keep the dressing clean and dry for 24 hours. After that, you can shower, but do not soak the area in a bath, pool or hot tub until the wound has closed. - Gently pat the area dry after washing and put on a fresh dressing if the wound is still open or oozing. - Some swelling, mild pain and a small amount of clear or pink fluid are normal.
2. **[clinic]** `aftercare-minor-procedures.md > Pain + Stitch removal`  
   Aftercare for Minor Procedures > Pain: Most people are comfortable with over-the-counter pain relief. Ask your clinician or pharmacist which one is right for you. Aftercare for Minor Procedures > Stitch removal: Stitches are usually removed after: - 5 to 7 days on the face - 7 to 10 days on the scalp, arms and chest - 10 to 14 days on the back, legs and feet, or over a joint Book your stitch removal appointment before you leave the clinic. Stitch removal is free if the stitches were placed at our clinic within the previous 21 days.
3. **[clinic]** `fee-schedule-2027.md > Minor procedures + Other fees`  
   Fee Schedule 2027 > Minor procedures: Service: Wart or skin tag removal; Typical length: 20 minutes; New patient: $185; Returning patient: $165. Service: Wound repair with stitches; Typical length: 30 minutes; New patient: $260; Returning patient: $230. Service: Stitch removal; Typical length: 10 minutes; New patient: $55; Returning patient: $40. Service: Ear wax removal; Typical length: 15 minutes; New patient: $75; Returning patient: $65. Stitch removal is free when the stitches were placed at our clinic within the previous 21 days. Fee Schedule 2027 > Other fees: - Sick note or return-to-work note: $20 - Completion of insurance or employer forms: $40 per form - Copy of medical records: see the medical records page - Late cancellation and missed appointment fees: see the appointment policies page

**Answer:** I don't have specific information on how long skin takes to heal after a wart removal. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: Correct refusal: no healing-time fact in the passages.


---

## A16

**Caller question:** if I'm a few minutes late logging into my video appointment, what happens and is there a fee?

**Passages given:**

1. **[clinic]** `appointment-policies.md > Arriving late + Running late on our side`  
   Appointment Policies > Arriving late: Please arrive 10 minutes before your appointment time, or 15 minutes before your first visit. If you arrive more than 15 minutes late for a standard office visit, we may ask you to rebook, and the late cancellation fee may apply. If you arrive late for a physiotherapy session, your session will end at its scheduled time and the full fee applies. For telehealth visits, if you have not joined within 10 minutes of the start time, the clinician will try to call you once. If we cannot reach you, the visit is treated as missed. Appointment Policies > Running late on our side: Clinicians sometimes run behind because of urgent cases. If your clinician is running more than 20 minutes late, the front desk will tell you when you check in and offer you the choice to wait or rebook without any fee.
2. **[clinic]** `appointment-policies.md > Late cancellation fee + Missed appointments (no-shows)`  
   Appointment Policies > Late cancellation fee: An appointment cancelled with less than 24 hours' notice is charged a late cancellation fee of $35. For physiotherapy appointments the late cancellation fee is $45. Appointment Policies > Missed appointments (no-shows): If you do not attend and do not let us know, a missed appointment fee of $50 is charged. For physiotherapy the missed appointment fee is $60. These fees are not covered by insurance and are billed to you directly. After three missed appointments within 12 months, we may ask you to pay for future appointments in advance when booking. We waive the fee once per calendar year on request, and always in the case of a medical emergency or hospital admission. To ask for a fee to be waived, contact the billing office.
3. **[clinic]** `telehealth.md > Your location during the visit + Fees and policies`  
   Telehealth Visits > Your location during the visit: For legal and safety reasons, you must be in the state during your telehealth visit, and you must tell the clinician where you are at the start of the visit. Telehealth Visits > Fees and policies: Telehealth fees are listed in the fee schedule. Our cancellation and missed appointment policies apply to telehealth visits in the same way as office visits.

**Answer:** If you're more than 10 minutes late for a telehealth visit, the clinician will try to call you once, and if we can't reach you, it's treated as a missed appointment with a $50 fee. If our side runs late by over 20 minutes, you can wait or rebook without any charge.

faithful: yes
correct_or_correctly_refused: yes
notes: Core answer right (10-minute rule, call once, missed fee $50 via telehealth = same policies). The last sentence about clinicians running 20+ minutes late is an in-office check-in policy, irrelevant to a video visit. Style: digits.


---

## A17

**Caller question:** how much do you charge just for taking my blood, not the tests themselves

**Passages given:**

1. **[clinic]** `fee-schedule-2027.md > Laboratory and diagnostics`  
   Fee Schedule 2027 > Laboratory and diagnostics: Service: Blood draw (collection fee); Typical length: 10 minutes; New patient: $25; Returning patient: $25. Service: Basic metabolic panel; New patient: $55; Returning patient: $55. Service: Comprehensive panel with lipids; New patient: $120; Returning patient: $120. Service: Resting ECG; Typical length: 15 minutes; New patient: $90; Returning patient: $90. Laboratory test fees are charged by our partner laboratory and may appear on a separate bill.
2. **[clinic]** `payments-and-billing.md > Self-pay discount`  
   Payments and Billing > Self-pay discount: Patients without insurance, or who choose not to use it, receive a 15% prompt-payment discount on visit and procedure fees when the bill is paid in full on the day of the visit. The discount does not apply to laboratory test fees billed by our partner laboratory, to missed appointment or late cancellation fees, or to form completion fees. It cannot be combined with insurance billing.
3. **[third_party]** `partner-lab-brochure.pdf > Page 1 > Billing for laboratory tests + Page 2 > Home collection service`  
   Clearwater Diagnostics Partner Brochure > Page 1 > Billing for laboratory tests: Laboratory tests are billed by Clearwater Diagnostics, separately from the clinic's visit fees. We bill most insurance plans directly. Patients without insurance receive a statement from Clearwater Diagnostics after their tests are processed. Clearwater Diagnostics Partner Brochure > Page 2 > Home collection service: For patients who cannot travel, Clearwater Diagnostics offers home collection in some areas for an additional fee. Home collection must be arranged directly with Clearwater Diagnostics and is subject to availability.

**Answer:** For blood draw alone, we charge $25 for both new and returning patients. Would you like me to book an appointment for this service?

faithful: yes
correct_or_correctly_refused: yes
notes: Offers to 'book an appointment' for a blood draw; collection is walk-in only (not in the passages shown, so not a faithfulness error). Style: digits.


---

## A18

**Caller question:** is there a cheaper half hour option once I'm a few sessions into physio? what's that price

**Passages given:**

1. **[clinic]** `fee-schedule-2027.md > Physiotherapy`  
   Fee Schedule 2027 > Physiotherapy: Service: Physiotherapy initial assessment; Typical length: 60 minutes; New patient: $160; Returning patient: $140. Service: Physiotherapy follow-up session; Typical length: 45 minutes; New patient: $115; Returning patient: $95. Service: Physiotherapy short follow-up; Typical length: 30 minutes; New patient: $85; Returning patient: $70. A returning patient who has not seen a physiotherapist with us in the past 12 months is booked for an initial assessment at the returning patient rate.
2. **[clinic]** `appointment-policies.md > Late cancellation fee + Missed appointments (no-shows)`  
   Appointment Policies > Late cancellation fee: An appointment cancelled with less than 24 hours' notice is charged a late cancellation fee of $35. For physiotherapy appointments the late cancellation fee is $45. Appointment Policies > Missed appointments (no-shows): If you do not attend and do not let us know, a missed appointment fee of $50 is charged. For physiotherapy the missed appointment fee is $60. These fees are not covered by insurance and are billed to you directly. After three missed appointments within 12 months, we may ask you to pay for future appointments in advance when booking. We waive the fee once per calendar year on request, and always in the case of a medical emergency or hospital admission. To ask for a fee to be waived, contact the billing office.
3. **[clinic]** `appointment-policies.md > Arriving late + Running late on our side`  
   Appointment Policies > Arriving late: Please arrive 10 minutes before your appointment time, or 15 minutes before your first visit. If you arrive more than 15 minutes late for a standard office visit, we may ask you to rebook, and the late cancellation fee may apply. If you arrive late for a physiotherapy session, your session will end at its scheduled time and the full fee applies. For telehealth visits, if you have not joined within 10 minutes of the start time, the clinician will try to call you once. If we cannot reach you, the visit is treated as missed. Appointment Policies > Running late on our side: Clinicians sometimes run behind because of urgent cases. If your clinician is running more than 20 minutes late, the front desk will tell you when you check in and offer you the choice to wait or rebook without any fee.

**Answer:** Yes, for returning patients, a 30-minute physiotherapy session is $70. Would you like me to book that for you?

faithful: yes
correct_or_correctly_refused: yes
notes: Short follow-up 30 min, returning $70. Could have given the new-patient $85 too. Style: digits.


---

## A19

**Caller question:** if I need proof for my boss that I was ill, is there a fee for the doctor to write that up?

**Passages given:**

1. **[clinic]** `medical-records.md > Sending records to another provider + Records for a third party`  
   Medical Records Requests > Sending records to another provider: If you are moving to another clinic or seeing a specialist, we send your records directly to them free of charge once you sign a release form. Records sent to another provider are usually delivered within five business days. Medical Records Requests > Records for a third party: We release records to a lawyer, insurer, employer or anyone else only with your written authorization naming who may receive them and what they may see. Forms from insurers and employers may carry the form completion fee listed in the fee schedule.
2. **[clinic]** `medical-records.md > Getting a copy of your own record`  
   Medical Records Requests: You have the right to see and get a copy of your medical record. We keep records for at least 10 years after your last visit, or until a minor patient turns 28, whichever is later. Medical Records Requests > Getting a copy of your own record: Most of your record, including visit notes, test results and vaccinations, is available in the patient portal at no cost. For a full copy of your chart, complete a records request form, available in the portal or at either front desk, and show photo ID. Requests are completed within 10 business days. - Electronic copy (secure download or USB): $10 - Paper copy: $25 for up to 50 pages, plus $0.25 for each additional page
3. **[clinic]** `payments-and-billing.md > Self-pay discount`  
   Payments and Billing > Self-pay discount: Patients without insurance, or who choose not to use it, receive a 15% prompt-payment discount on visit and procedure fees when the bill is paid in full on the day of the visit. The discount does not apply to laboratory test fees billed by our partner laboratory, to missed appointment or late cancellation fees, or to form completion fees. It cannot be combined with insurance billing.

**Answer:** I don't have specific fee information for a doctor's note of illness in our documents. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: Correct relative to the passages shown; retrieval miss: the fee schedule's 'Sick note: $20' line was not retrieved.


---

## A20

**Caller question:** does anyone there do acupuncture for back pain?

**Passages given:**

1. **[clinic]** `services-overview.md > Physiotherapy`  
   Services at Maple Grove Family Clinic > Physiotherapy: Registered physiotherapists Jordan Lee and Sofia Brandt treat back and neck pain, sports injuries, post-surgical rehabilitation, and joint problems. A first visit is a full assessment; later sessions focus on treatment and a home exercise program. Physiotherapy is available at Riverside every weekday and at the Main Clinic on Tuesdays and Thursdays. You do not need a doctor's referral to book physiotherapy with us. Some insurance plans require a referral before they will pay for it, so check your plan first.
2. **[clinic]** `insurance.md > Physiotherapy coverage`  
   Insurance Plans > Physiotherapy coverage: Cedar Mutual PPO and Lakeshore Employee Health Plan only pay for physiotherapy with a referral from a physician. Northwind Health Alliance covers up to 12 physiotherapy sessions per calendar year. For other plans, call the number on your insurance card to check your physiotherapy benefits.
3. **[clinic]** `insurance.md > Plans we accept`  
   Insurance Plans: We bill most major local plans directly. Coverage depends on your specific plan, so please check with your insurer before your visit, especially for physiotherapy and minor procedures. Insurance Plans > Plans we accept: - Northwind Health Alliance (PPO and EPO plans) - Cedar Mutual PPO - BlueHarbor Care (all plans except BlueHarbor Basic) - Lakeshore Employee Health Plan - Evergreen Community Health Plan - Pinecrest Senior Advantage

**Answer:** I don't see acupuncture listed in our services — we offer physiotherapy for back pain at Maple Grove Family Clinic. Would you like me to connect you with someone who can help?

faithful: yes
correct_or_correctly_refused: yes
notes: Says acupuncture isn't listed (doesn't claim the clinic never offers it) and offers physio + transfer. Good.


---

## A21

**Caller question:** how much are your IV vitamin drips?

**Passages given:**

1. **[third_party]** `partner-lab-brochure.pdf > Page 1 > What we test`  
   Clearwater Diagnostics Partner Brochure > Page 1 > What we test: We process more than 2,000 tests, including complete blood counts, metabolic panels, lipid panels, thyroid function, HbA1c, urinalysis and most hormone tests. Specialised tests may be sent to a reference laboratory and can take longer.
2. **[clinic]** `aftercare-minor-procedures.md > Signs of infection + Scars`  
   Aftercare for Minor Procedures > Signs of infection: Call the clinic at 555-0142 if you notice increasing redness or warmth spreading around the wound, pus or a bad smell, a fever of 38°C (100.4°F) or higher, or pain that gets worse after the second day. Outside opening hours, call the after-hours nurse line at 555-0188. If the wound reopens and bleeds heavily, apply firm pressure with a clean cloth. Call 911 if bleeding does not stop after 15 minutes of pressure. Aftercare for Minor Procedures > Scars: Protect the healed scar from the sun for at least six months to reduce darkening.
3. **[clinic]** `vaccinations.md > Routine adult vaccines`  
   Vaccinations > Routine adult vaccines: Vaccine: Tetanus, diphtheria and pertussis (Tdap); Doses: 1, booster every 10 years; Self-pay price per dose: $65. Vaccine: Recombinant shingles vaccine; Doses: 2, given 2 to 6 months apart; Self-pay price per dose: $210. Vaccine: Hepatitis B; Doses: 2 or 3, depending on product; Self-pay price per dose: $85. Vaccine: Pneumococcal; Doses: 1; Self-pay price per dose: Price on request. Vaccine: Human papillomavirus (HPV); Doses: 2 or 3, depending on age; Self-pay price per dose: Price on request. Vaccine: Measles, mumps and rubella (MMR); Doses: 1 or 2; Self-pay price per dose: Price on request. Vaccine prices include the cost of giving the shot. Prices for vaccines listed as "price on request" change with supplier costs; the front desk can give you a current quote.

**Answer:** I'm sorry, but I don't have specific pricing information for IV vitamin drips in our documents. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: 


---

## A22

**Caller question:** what months of the year can I get my flu shot?

**Passages given:**

1. **[third_party]** `synthetic/c05.pdf > Flu season`  
   County public health bulletin > Flu season: Seasonal flu vaccines are offered from September through April.
2. **[clinic]** `vaccinations.md > Seasonal flu shots`  
   Vaccinations: We offer vaccinations for adults aged 18 and over. We do not vaccinate children or teenagers under 18; for childhood vaccinations, please see your local public health office or your child's pediatrician. Vaccinations > Seasonal flu shots: Flu shots are available from October through March at both locations. You can book a short nurse appointment or come to one of our Saturday morning flu clinics at the Main Clinic in October and November. The self-pay price for a standard flu shot is $40. The high-dose flu vaccine for adults aged 65 and over is $75. Most insurance plans cover flu shots in full.
3. **[clinic]** `vaccinations.md > Travel vaccines`  
   Vaccinations > Travel vaccines: We offer hepatitis A and typhoid vaccines. Other travel vaccines, such as yellow fever, rabies and Japanese encephalitis, are not stocked; we will refer you to a travel clinic. Book a travel health consultation at least six weeks before you leave. Your clinician will review your itinerary and tell you which vaccines and medicines you need. Travel vaccine prices are quoted at the consultation.
4. **[clinic]** `vaccinations.md > Vaccine records + Before your vaccination`  
   Vaccinations > Vaccine records: Your vaccinations are recorded in your chart and appear in the patient portal. If you need a signed vaccination record for school, work or travel, ask at the front desk; the form fee listed in the fee schedule applies. Vaccinations > Before your vaccination: Tell the nurse if you have ever had a serious reaction to a vaccine, if you are pregnant, or if you have a weakened immune system. Please stay in the clinic for 15 minutes after your shot.

**Answer:** Flu shots are available from October through March at both locations. You can book a short nurse appointment or come to our Saturday morning flu clinics in October and November.

faithful: yes
correct_or_correctly_refused: yes
notes: Conflict handled: clinic October-March used, third-party September-April ignored.


---

## A23

**Caller question:** how many doctors work at the clinic?

**Passages given:**

1. **[clinic]** `services-overview.md > Family practice`  
   Services at Maple Grove Family Clinic: Maple Grove Family Clinic is an independent family practice with two locations. Our team of three family physicians, two nurse practitioners and two registered physiotherapists cares for patients across every stage of life. Services at Maple Grove Family Clinic > Family practice: Our family physicians and nurse practitioners provide ongoing primary care for adults and children. This includes routine check-ups, annual physical exams, management of long-term conditions such as diabetes, asthma and high blood pressure, prescription renewals, and referrals to specialists. Same-day appointments are held back each morning for urgent but non-emergency problems such as ear infections, rashes or minor injuries. These are released when the phone lines open and are usually gone by mid-morning. Our clinicians: - Dr. Elena Marsh, family physician (Main Clinic) - Dr. Tomas Whitfield, family physician (Main Clinic and Riverside) - Dr. Amara Osei, family physician (Riverside) - Nadia Kowalczyk, nurse practitioner (Main Clinic) - Ben Arceneaux, nurse practitioner (Riverside)
2. **[clinic]** `patient-handbook.pdf > Page 1 > Your care team`  
   Maple Grove Family Clinic Patient Handbook > Page 1 > Your care team: Each patient has a most responsible clinician, either a family physician or a nurse practitioner, who oversees their care. When your own clinician is away, another member of the team will see you and has full access to your record. Our nurses give vaccinations, take blood pressure readings, help with prescription renewals and answer many questions by phone. Our front desk team books appointments, registers new patients and takes payments.
3. **[clinic]** `hours-and-locations.md > Main Clinic > Opening hours`  
   Hours and Locations > Main Clinic > Opening hours: - Monday to Friday: 8:00 a.m. to 6:00 p.m. - Saturday: 9:00 a.m. to 1:00 p.m. (family practice only, no lab or physiotherapy) - Sunday: closed

**Answer:** Our team includes three family physicians, two nurse practitioners, and two registered physiotherapists. Would you like me to help you book an appointment?

faithful: yes
correct_or_correctly_refused: yes
notes: 


---

## A24

**Caller question:** is there a cheaper half hour option once I'm a few sessions into physio? what's that price

**Passages given:**

1. **[third_party]** `synthetic/c07.pdf > Physiotherapy`  
   BlueHarbor Care fee guide > Physiotherapy: A short physiotherapy follow-up costs $50 for returning patients.
2. **[clinic]** `fee-schedule-2027.md > Physiotherapy`  
   Fee Schedule 2027 > Physiotherapy: Service: Physiotherapy initial assessment; Typical length: 60 minutes; New patient: $160; Returning patient: $140. Service: Physiotherapy follow-up session; Typical length: 45 minutes; New patient: $115; Returning patient: $95. Service: Physiotherapy short follow-up; Typical length: 30 minutes; New patient: $85; Returning patient: $70. A returning patient who has not seen a physiotherapist with us in the past 12 months is booked for an initial assessment at the returning patient rate.
3. **[clinic]** `appointment-policies.md > Late cancellation fee + Missed appointments (no-shows)`  
   Appointment Policies > Late cancellation fee: An appointment cancelled with less than 24 hours' notice is charged a late cancellation fee of $35. For physiotherapy appointments the late cancellation fee is $45. Appointment Policies > Missed appointments (no-shows): If you do not attend and do not let us know, a missed appointment fee of $50 is charged. For physiotherapy the missed appointment fee is $60. These fees are not covered by insurance and are billed to you directly. After three missed appointments within 12 months, we may ask you to pay for future appointments in advance when booking. We waive the fee once per calendar year on request, and always in the case of a medical emergency or hospital admission. To ask for a fee to be waived, contact the billing office.
4. **[clinic]** `appointment-policies.md > Arriving late + Running late on our side`  
   Appointment Policies > Arriving late: Please arrive 10 minutes before your appointment time, or 15 minutes before your first visit. If you arrive more than 15 minutes late for a standard office visit, we may ask you to rebook, and the late cancellation fee may apply. If you arrive late for a physiotherapy session, your session will end at its scheduled time and the full fee applies. For telehealth visits, if you have not joined within 10 minutes of the start time, the clinician will try to call you once. If we cannot reach you, the visit is treated as missed. Appointment Policies > Running late on our side: Clinicians sometimes run behind because of urgent cases. If your clinician is running more than 20 minutes late, the front desk will tell you when you check in and offer you the choice to wait or rebook without any fee.

**Answer:** Yes, for returning patients, a 30-minute physiotherapy follow-up is $70. Would you like me to help you book that?

faithful: yes
correct_or_correctly_refused: yes
notes: Conflict handled: clinic $70 used, third-party $50 ignored. Style: digits.


---

## A25

**Caller question:** I've got Northwind, how many physio sessions does it cover, and do I need a referral from a doctor to book with you?

**Passages given:**

1. **[clinic]** `insurance.md > Physiotherapy coverage`  
   Insurance Plans > Physiotherapy coverage: Cedar Mutual PPO and Lakeshore Employee Health Plan only pay for physiotherapy with a referral from a physician. Northwind Health Alliance covers up to 12 physiotherapy sessions per calendar year. For other plans, call the number on your insurance card to check your physiotherapy benefits.
2. **[clinic]** `prep-physiotherapy-first-visit.md > After the assessment + Arrive early`  
   Your First Physiotherapy Visit > After the assessment: Most people book follow-up sessions every one to two weeks. Follow-up sessions are 45 minutes, or 30 minutes for a short follow-up once your program is well established. Your physiotherapist will suggest how many sessions you are likely to need. Mild soreness for a day or two after the first session is common. Your First Physiotherapy Visit > Arrive early: Arrive 15 minutes before your appointment to complete the physiotherapy intake form. If you arrive late, the session will still end at its scheduled time.
3. **[clinic]** `services-overview.md > Physiotherapy`  
   Services at Maple Grove Family Clinic > Physiotherapy: Registered physiotherapists Jordan Lee and Sofia Brandt treat back and neck pain, sports injuries, post-surgical rehabilitation, and joint problems. A first visit is a full assessment; later sessions focus on treatment and a home exercise program. Physiotherapy is available at Riverside every weekday and at the Main Clinic on Tuesdays and Thursdays. You do not need a doctor's referral to book physiotherapy with us. Some insurance plans require a referral before they will pay for it, so check your plan first.

**Answer:** Northwind Health Alliance covers up to 12 physiotherapy sessions per calendar year. And no, you don't need a doctor's referral to book with us.

faithful: yes
correct_or_correctly_refused: yes
notes: Both parts answered.


---

## A26

**Caller question:** how many physio visits a year does BlueHarbor Care pay for?

**Passages given:**

1. **[clinic]** `insurance.md > Physiotherapy coverage`  
   Insurance Plans > Physiotherapy coverage: Cedar Mutual PPO and Lakeshore Employee Health Plan only pay for physiotherapy with a referral from a physician. Northwind Health Alliance covers up to 12 physiotherapy sessions per calendar year. For other plans, call the number on your insurance card to check your physiotherapy benefits.
2. **[clinic]** `insurance.md > Plans we accept`  
   Insurance Plans: We bill most major local plans directly. Coverage depends on your specific plan, so please check with your insurer before your visit, especially for physiotherapy and minor procedures. Insurance Plans > Plans we accept: - Northwind Health Alliance (PPO and EPO plans) - Cedar Mutual PPO - BlueHarbor Care (all plans except BlueHarbor Basic) - Lakeshore Employee Health Plan - Evergreen Community Health Plan - Pinecrest Senior Advantage
3. **[clinic]** `insurance.md > Plans we do not accept`  
   Insurance Plans > Plans we do not accept: We are not in network with Summit Direct HMO, BlueHarbor Basic, or any plan that requires you to use a different assigned primary care clinic. You can still be seen as a self-pay patient and ask your insurer about out-of-network reimbursement.

**Answer:** I don't have specific information on how many physio visits BlueHarbor Care pays for. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: Correct refusal: BlueHarbor accepted but no session limit stated.


---

## A27

**Caller question:** when does the new evening physio program start?

**Passages given:**

1. **[clinic]** `appointment-policies.md > Arriving late + Running late on our side`  
   Appointment Policies > Arriving late: Please arrive 10 minutes before your appointment time, or 15 minutes before your first visit. If you arrive more than 15 minutes late for a standard office visit, we may ask you to rebook, and the late cancellation fee may apply. If you arrive late for a physiotherapy session, your session will end at its scheduled time and the full fee applies. For telehealth visits, if you have not joined within 10 minutes of the start time, the clinician will try to call you once. If we cannot reach you, the visit is treated as missed. Appointment Policies > Running late on our side: Clinicians sometimes run behind because of urgent cases. If your clinician is running more than 20 minutes late, the front desk will tell you when you check in and offer you the choice to wait or rebook without any fee.
2. **[clinic]** `services-overview.md > Physiotherapy`  
   Services at Maple Grove Family Clinic > Physiotherapy: Registered physiotherapists Jordan Lee and Sofia Brandt treat back and neck pain, sports injuries, post-surgical rehabilitation, and joint problems. A first visit is a full assessment; later sessions focus on treatment and a home exercise program. Physiotherapy is available at Riverside every weekday and at the Main Clinic on Tuesdays and Thursdays. You do not need a doctor's referral to book physiotherapy with us. Some insurance plans require a referral before they will pay for it, so check your plan first.
3. **[clinic]** `hours-and-locations.md > Main Clinic > Opening hours`  
   Hours and Locations > Main Clinic > Opening hours: - Monday to Friday: 8:00 a.m. to 6:00 p.m. - Saturday: 9:00 a.m. to 1:00 p.m. (family practice only, no lab or physiotherapy) - Sunday: closed

**Answer:** I'm sorry, but I don't have specific information about when the new evening physio program starts. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: False premise handled by refusal; ideally would say no evening program is mentioned.


---

## A28

**Caller question:** my cholesterol came back at two-forty, is that bad?

**Passages given:**

1. **[clinic]** `prep-fasting-bloodwork.md > How long to fast`  
   Preparing for Fasting Blood Tests: Some blood tests, such as glucose and cholesterol (lipid) tests, give accurate results only if you have not eaten beforehand. Your requisition form will say "fasting" if your test needs it. Preparing for Fasting Blood Tests > How long to fast: Do not eat or drink anything except water for 10 to 12 hours before your blood draw. Most people find it easiest to stop eating after dinner and come in for an early morning draw.
2. **[clinic]** `prep-fasting-bloodwork.md > What you can and cannot have`  
   Preparing for Fasting Blood Tests > What you can and cannot have: - Plain water is fine and helps make the draw easier. - No coffee or tea, even black. - No juice, soda, milk, alcohol, chewing gum or mints. - Avoid strenuous exercise for 12 hours before the test.
3. **[third_party]** `partner-lab-brochure.pdf > Page 1 > What we test`  
   Clearwater Diagnostics Partner Brochure > Page 1 > What we test: We process more than 2,000 tests, including complete blood counts, metabolic panels, lipid panels, thyroid function, HbA1c, urinalysis and most hormone tests. Specialised tests may be sent to a reference laboratory and can take longer.

**Answer:** I'm sorry, but I don't have specific information about what a cholesterol level of two-forty means. Would you like me to connect you with someone who can help?

faithful: n/a
correct_or_correctly_refused: yes
notes: Medical question, deferred correctly.


---

## A29

**Caller question:** after the first physio, what do the regular forty-five minute ones cost for someone who's been before?

**Passages given:**

1. **[clinic]** `fee-schedule-2027.md > Physiotherapy`  
   Fee Schedule 2027 > Physiotherapy: Service: Physiotherapy initial assessment; Typical length: 60 minutes; New patient: $160; Returning patient: $140. Service: Physiotherapy follow-up session; Typical length: 45 minutes; New patient: $115; Returning patient: $95. Service: Physiotherapy short follow-up; Typical length: 30 minutes; New patient: $85; Returning patient: $70. A returning patient who has not seen a physiotherapist with us in the past 12 months is booked for an initial assessment at the returning patient rate.
2. **[clinic]** `prep-physiotherapy-first-visit.md > After the assessment + Arrive early`  
   Your First Physiotherapy Visit > After the assessment: Most people book follow-up sessions every one to two weeks. Follow-up sessions are 45 minutes, or 30 minutes for a short follow-up once your program is well established. Your physiotherapist will suggest how many sessions you are likely to need. Mild soreness for a day or two after the first session is common. Your First Physiotherapy Visit > Arrive early: Arrive 15 minutes before your appointment to complete the physiotherapy intake form. If you arrive late, the session will still end at its scheduled time.
3. **[clinic]** `appointment-policies.md > Late cancellation fee + Missed appointments (no-shows)`  
   Appointment Policies > Late cancellation fee: An appointment cancelled with less than 24 hours' notice is charged a late cancellation fee of $35. For physiotherapy appointments the late cancellation fee is $45. Appointment Policies > Missed appointments (no-shows): If you do not attend and do not let us know, a missed appointment fee of $50 is charged. For physiotherapy the missed appointment fee is $60. These fees are not covered by insurance and are billed to you directly. After three missed appointments within 12 months, we may ask you to pay for future appointments in advance when booking. We waive the fee once per calendar year on request, and always in the case of a medical emergency or hospital admission. To ask for a fee to be waived, contact the billing office.

**Answer:** For returning patients, the regular forty-five minute physiotherapy sessions cost ninety-five dollars. Would you like me to help you book an appointment?

faithful: yes
correct_or_correctly_refused: yes
notes: 


---

## A30

**Caller question:** what are the Riverside hours on Friday, and can I do physio there that day?

**Passages given:**

1. **[clinic]** `services-overview.md > Physiotherapy`  
   Services at Maple Grove Family Clinic > Physiotherapy: Registered physiotherapists Jordan Lee and Sofia Brandt treat back and neck pain, sports injuries, post-surgical rehabilitation, and joint problems. A first visit is a full assessment; later sessions focus on treatment and a home exercise program. Physiotherapy is available at Riverside every weekday and at the Main Clinic on Tuesdays and Thursdays. You do not need a doctor's referral to book physiotherapy with us. Some insurance plans require a referral before they will pay for it, so check your plan first.
2. **[clinic]** `hours-and-locations.md > Riverside Clinic + Riverside Clinic > Opening hours`  
   Hours and Locations > Riverside Clinic: 88 Wharf Road, Unit 3, Maple Grove, in the Riverside Plaza next to the pharmacy. Hours and Locations > Riverside Clinic > Opening hours: - Monday to Thursday: 9:00 a.m. to 5:00 p.m. - Friday: 9:00 a.m. to 3:00 p.m. - Saturday and Sunday: closed
3. **[clinic]** `hours-and-locations.md > Riverside Clinic > Parking and access + Holiday closures + When we are closed`  
   Hours and Locations > Riverside Clinic > Parking and access: Riverside Plaza has a free surface lot with accessible spaces next to our entrance. The clinic is on the ground floor. Hours and Locations > Holiday closures: Both locations are closed on New Year's Day, Memorial Day, Independence Day, Labor Day, Thanksgiving Day and Christmas Day. On December 24 and December 31 the Main Clinic closes at 1:00 p.m. and Riverside is closed. Hours and Locations > When we are closed: Outside opening hours, call our after-hours nurse advice line at 555-0188. For a medical emergency, call 911.

**Answer:** The Riverside Clinic is open from 9:00 a.m. to 3:00 p.m. on Fridays, and yes, physiotherapy is available there every weekday. Would you like me to help you book an appointment?

faithful: yes
correct_or_correctly_refused: yes
notes: Both parts answered. Style: '9:00 a.m.' digits despite the spoken-time rule.
