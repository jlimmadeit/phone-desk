---
name: iphone-account-signup
description: Set up a new email or app account on the user's iPhone, including TikTok signup, email verification, strong password autofill, and a profile photo. Use for account creation and the related setup on the phone.
---

# iPhone account signup

## Ask before opening signup

- Ask for the recovery email first, or confirm the address and its specific use if the user already supplied both in this request. Distinguish the app's sign-in address from the mailbox provider's recovery address. Confirm before assigning an existing address a new role.
- Ask for the user's birthday at the start of each fresh signup unless he already gave it for this signup. Confirm ambiguous date formats and use the date they give. Keep birthdays, email addresses, passwords, and verification codes out of the skill and durable notes.
- If a new mailbox is needed, propose Proton Mail first and confirm the provider before opening signup. Offer Hotmail as an alternative. If Microsoft presents a press-and-hold human check, ask whether the user wants to handle that step. Follow the provider they choose. If an existing mailbox was approved for the app, use it directly.
- Treat a request to create the account as authorization for ordinary signup steps with the specified information. Reuse decisions already made for that signup. Ask only when a new decision is needed or when the active tool requires confirmation or handoff, including for binding terms at the point of acceptance. Each provider's terms are a separate decision.

## Set up the account on the phone

1. Use the physical iPhone through Phone Desk when the user asks to do it on the phone. Check the live frame after navigation, verification, and each submission. When the expected screen fails to appear, inspect the current screen before retrying or switching apps. If a signup gets interrupted, resume the existing flow before starting another one.
2. When available and authorized, use the phone or browser's built-in strong-password generator and autofill. Check which password manager and account will store the new credential. Ask if the destination is unclear or requires separate consent. Preserve existing saved credentials. A browser prompt that says **Update password** can refer to an existing entry. Keep the field masked, avoid capturing a generated password preview, and keep credentials out of chat, logs, and project files. If the password is optional, use the verified-email flow when suitable and report that choice. If a secure prompt does not respond to remote input, give the user the exact action and resume from the next screen.
3. For a human check, advance to the prompt and identify what the provider asks. To reduce manual effort, perform the ordinary on-screen interaction only when the active tool and provider allow automation and any required action-time confirmation has been given. Respect a required human handoff. If the prompt needs the user, describe the single physical action and leave the screen open. Keep the verification in the provider's normal flow.
4. Confirm the new mailbox opens before relying on it for an app signup. If authorized to check a mailbox, use the latest matching verification message, confirm its recipient and provider, and enter the code only into the matching prompt. Resume the same app session after checking mail. Report the exact blocker if verification fails. Check the visible result before requesting a fresh code.
5. Fill in the requested in-app profile details. When the user authorizes any picture of themselves, choose a clear solo selfie from the iPhone's **Selfies** album, crop it for the avatar, and verify the profile shows the saved photo. Leave **Post this photo to Story** unchecked. Use existing photo access and request approval if the app needs broader access. Keep optional marketing and cross-device login saving off unless the user asks for them.
6. Verify the signed-in account, handle, and avatar in the app. Report the verified sign-in email, the handle, and any remaining setup steps. Leave the phone on a required handoff screen or the screen the user requested. On completion, follow the phone workspace's normal Home Screen convention.
