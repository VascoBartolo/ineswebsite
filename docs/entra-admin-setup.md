# Microsoft Entra External ID — admin sign-in setup

How Inês signs in to the admin panel (`/admin`) with Microsoft Entra External ID instead of
the shared password. It covers only the admin panel for now. Client accounts come later with the
planos de acompanhamento and will use this same tenant and app registration.

**How it works:** "Entrar com Microsoft" sends the browser to the tenant's sign-in page
(`<subdomain>.ciamlogin.com`). Inês types her email and password, then the code emailed to her.
The tenant sends her back to `/api/auth/callback`. The backend checks the ID token, and if the
token carries the `admin` role, it gives her the same admin session cookie the password login
gives today. Code: `backend/oidc.py`, `backend/auth_routes.py`.

**Before you start:**
- About 1.5–2 hours in the Microsoft Entra admin center (`entra.microsoft.com`).
- **Portal labels change over time.** The paths below follow Microsoft Learn as read on
  2026-12-28. If a label differs, use the search bar at the top of the admin center. Places where
  the docs were unclear are marked **(not confirmed)**.
- **Never put the client secret in git, in this file, or in a chat.** It goes straight from the
  portal into the `az` command in step 8.
- **Cost:** the core service is free for the first 50,000 monthly active users, and MFA is
  included in that. **Enable no paid add-ons:** no SMS, no ID Governance, no Global Secure
  Access, no custom domain or Front Door. If the portal offers one, decline it.

## 1. Create the external tenant

1. Sign in to `entra.microsoft.com` with your own account.
2. Go to **Entra ID → Overview → Manage tenants → Create**, choose **External**, then
   **Continue**.
3. When offered a 30-day free trial or **Use Azure Subscription**, choose **Use Azure
   Subscription**. The trial ends after 30 days. Microsoft's pricing page says External ID
   "requires an Azure subscription for billing". The subscription is for billing only: below
   50,000 users a month nothing is charged.
   > This corrects the plan, which said no subscription was needed. Microsoft's docs only
   > require one for SMS and over 50,000 users, but the non-trial create form asks for one.
4. **Basics** tab:
   - **Tenant Name:** `IB Nutrição`. This is shown on the sign-in page.
   - **Domain Name:** e.g. `ibnutricao`. It becomes `ibnutricao.ciamlogin.com` and can't be
     changed.
   - **Country/Region:** **Portugal**. It can't be changed later. For EU countries Microsoft
     stores and processes most data inside the EU Data Boundary. Microsoft lists a few
     exceptions, such as some MFA logs.
5. **Add a subscription:** subscription `8a6d121a-51ff-446b-ab5b-dbce1beae7d0`, resource group
   **`rg-ibnutricao-identity`**. That group already exists (France Central) and has a €5/month
   budget, `entra-tenant-5eur`, which alerts the subscription owners at 50% and 100% of actual
   spend and at 100% of forecast spend. Any charge on the tenant therefore raises an alert.
   **Review + Create**. Creation can take up to 30 minutes.
6. Switch to the new tenant (top-right account menu → **Switch directory**). Note down:
   - the **tenant ID** (**Entra ID → Overview**);
   - the **subdomain** (`ibnutricao`).

   Every step below happens inside the new tenant.

### Make Inês a second administrator of the tenant

That way her access never depends on your account alone.

7. **Entra ID → Users → New user → Create new user**. Use an admin name such as
   `ines.admin@ibnutricao.onmicrosoft.com` and give it a strong password. On the
   **Assignments** tab, choose **+ Add role → Global Administrator → Select**, then
   **Review + create**. Give Inês the password and have her set up MFA on her first sign-in.
   - **Use "Create new user", not "Invite external user".** Invited users are for
     administration only and can't use the sign-in flow.
   - **This account manages the tenant. It is not the one she uses on the website.** She only
     uses it to sign in to `entra.microsoft.com`, e.g. if your account is ever unavailable. On
     the website she signs in with her usual Gmail address (step 5 creates that account).
     Keep the two apart: Global Administrators skip the "Assignment required" check, and a
     website login shouldn't hold tenant-wide rights.

## 2. Register the web app

1. **Entra ID → App registrations → New registration**.
   - **Name:** `IB Nutrição — site`.
   - **Supported account types:** **Single tenant only**. This is what Microsoft recommends for
     external tenants.
   - **Redirect URI:** platform **Web**, `https://inesbandarranutricao.com/api/auth/callback`.
   - **Register.**
2. Note the **Application (client) ID** from the Overview page.
3. **Authentication** (the Redirect URI configuration tab) → **Add Redirect URI → Web**. Add:

   | Redirect URI | Why |
   |---|---|
   | `https://inesbandarranutricao.com/api/auth/callback` | already added in step 1 |
   | `https://inesbandarranutricao.com/admin` | where Entra returns after "Terminar sessão". Microsoft requires the sign-out return address to be a registered redirect URI. |
   | `http://localhost:5173/api/auth/callback` | local testing. Vite's default port; `vite.config.js` sets no other. |
   | `http://localhost:5173/admin` | local sign-out return |

   - **Settings** tab of the same Authentication page (**Definições** in Portuguese) →
     **Front-channel logout URL**: `https://inesbandarranutricao.com/admin`. The site doesn't
     rely on it: "Terminar sessão" clears the site cookie itself and then sends the browser to
     Entra's sign-out page.
   - On that tab, leave the rest **off**: both implicit-grant boxes (access tokens and ID
     tokens), **Allow public client flows** and **Enable native authentication**. The site
     uses the authorization code flow with a client secret and needs none of them.
   - **Save.**
4. **Certificates & secrets → Client secrets → New client secret**. Description
   `ibn-backend`, expiry **12 months** (Microsoft recommends under 12; the maximum is 24).
   **Note the expiry date** in the password manager next to the client ID: the secret must be
   renewed before it.
   - Copy the **Value** (not the Secret ID) straight into step 8. It is shown only once.
   - **Put the expiry date in your calendar, a month early.** When the secret expires, sign-in
     fails with "Não foi possível confirmar o início de sessão" until a new secret is set
     (step 8 again).
5. **API permissions.** A new registration lists only `User.Read`. The site doesn't call
   Microsoft Graph; it only needs the sign-in scopes it asks for (`openid profile email`).
   - **Add a permission → Microsoft Graph → Delegated permissions →** under *OpenId
     permissions* tick `openid`, `profile` and `email` → **Add permissions**.
   - Remove `User.Read` (**… → Remove permission**). The site never uses it, and fewer
     permissions is better. `offline_access` isn't needed either: the site uses no refresh
     tokens.
   - **Grant admin consent for <tenant>**, then check that the status column says it is granted
     for all three.

## 3. The `admin` app role

1. **App registrations → IB Nutrição — site → App roles → Create app role**:
   - **Display name:** `Admin`
   - **Allowed member types:** **Users/Groups**
   - **Value:** `admin` (exactly this; the backend checks for it)
   - **Description:** `Acesso ao painel de administração`
   - Tick **Do you want to enable this app role?** → **Apply**.

   (One Microsoft page says roles are created "by modifying the application manifest". The
   how-to page uses the portal path above. If the button isn't there, add the role in
   **Manifest** under `appRoles`.)
2. **Enterprise applications → All applications → IB Nutrição — site → Properties →
   Assignment required? → Yes → Save.** Unassigned accounts are then refused by Entra before
   they reach the site. The backend also refuses any token without the `admin` role, so this is
   a second gate.

The assignment itself is done in step 5, once Inês's website account exists.

## 4. Sign-in method and user flow

1. **Entra ID → Authentication methods → Email OTP → Enable**, target **All users**, **Save**.
   This is the emailed code used as the second step.
2. **Entra ID → External Identities → User flows → New user flow**:
   - **Name:** `signin-ib`
   - **Enable self-service sign-up** (*Ativar a inscrição self-service*): leave it **ticked
     for now**. Inês needs it to create her account in step 5. Step 6 switches it off.
   - **Local account type → Email + password** (*E-mail+palavra-passe*). Not "Email one-time
     passcode": the emailed code can only be the second step if the first step is a password.
   - **Attributes to collect → Display Name.** The summary under the button should read
     "E-mail (identificador), Palavra-passe (apenas conta local), Display Name". Then
     **Create**.
3. Open the flow **→ Applications → Add application →** `IB Nutrição — site` **→ Select**.
   An app can have only one user flow.
4. **Claims:** nothing to configure. The backend asks for the scopes `openid profile email`,
   which return `email` and `name`. `roles` is added automatically for users with an app role.
   Step 7 checks that it actually arrives.

### Second step at every sign-in (MFA by email code)

5. **Entra ID → Conditional Access → Policies → New policy**:
   - **Name:** `MFA admin site`
   - **Users:** All users. Exclude your own admin account as a break-glass account, so a
     mistake here can't lock you out of the tenant.
   - **Target resources:** `IB Nutrição — site`
   - **Grant → Grant access → Require multifactor authentication**
   - **Enable policy: On → Create.**
   - **(not confirmed)** Conditional Access may first need **security defaults** turned off
     (**Entra ID → Overview → Properties → Manage security defaults**). Only do this if the
     policy page asks for it.
6. "Every sign-in" is enforced by the site, not by a portal setting: the backend sends
   `prompt=login`, so Entra asks for the password and the email code each time "Entrar com
   Microsoft" is clicked, even when a Microsoft session is still open. After that, the site's
   own session lasts 7 days from the last use, and never more than 30 days after the sign-in,
   however often she uses it.

### Language and branding

7. **Company branding** (search "Company branding") **→ Default sign-in → Edit**:
   - **Basics:** page background colour `#A75B5E` (mauve). Favicon: a 32×32 PNG of the logo.
     The site's own favicon, `vermelho-96.png`, is too big for the portal. Make one on the
     Mac with `sips -z 32 32 website/public/images/vermelho.png --out ib-favicon-32.png`.
   - **Sign-in form:** banner logo and square logo from `website/public/images/vermelho.png`.
     It is 599×600, so the portal may ask for a smaller size or file. Export one at the size
     it asks for.
   - **Footer:** Privacy & Cookies → `https://inesbandarranutricao.com/politica-de-privacidade`.
   - Accent colour crimson `#B94448`: if the portal has no button-colour field, set it with
     **Layout → Custom CSS**. **(not confirmed)** which fields the external-tenant branding
     page offers.
8. **Company branding → Browser language customizations → Add browser language →
   Portuguese (Portugal).** The backend also sends `ui_locales=pt-PT`, so the page opens in
   Portuguese whatever the phone's language. To change the wording, open **User flows →
   signin-ib → Languages → Portuguese (Portugal)**, download the defaults, edit them and upload
   the file.

## 5. Inês's website account and the role

1. Once the code is deployed (step 8, with the password fallback still on), Inês opens
   `https://inesbandarranutricao.com/admin` → **Entrar com Microsoft** → the link to create an
   account. She types her Gmail address, chooses a **new** password for this account (not her
   Gmail password: Google isn't involved, the address is only her username), her name, then
   the code emailed to her Gmail. The site shows "Esta conta Microsoft não tem acesso ao
   painel", which is expected: she has no role yet.
2. In the portal: **Enterprise applications → IB Nutrição — site → Users and groups → Add
   user/group →** her account **→ Select a role → Admin → Assign.**
3. If you want a support account for yourself, do the same with your own email. Leave it out
   otherwise: fewer admin accounts is better.

## 6. Close sign-up (required)

Until now anyone who finds the sign-in page can create an account in the tenant. Such an account
can't enter the panel: it has no `admin` role, and "Assignment required" refuses it. Close
sign-up anyway, so the tenant holds only the accounts you made. **Do it only after step 5**,
once Inês's account exists. Existing accounts keep signing in.

**In the portal (try this first):** **External Identities → User flows → signin-ib**. Untick
**Enable self-service sign-up** (*Ativar a inscrição self-service*) and save. The new-flow form
has this box, so the flow's own settings probably have it too. **(not confirmed** that it can be
changed after the flow is created**.)** If it isn't there, use Microsoft Graph instead:

1. Open Graph Explorer (`https://developer.microsoft.com/graph/graph-explorer`) and sign in
   with your admin account **of the external tenant**. If it lands in your usual directory,
   add `?tenant=ibnutricao.onmicrosoft.com` to its address. **(not confirmed:** Microsoft's
   page doesn't mention Graph Explorer.**)** When asked, consent to
   `EventListener.ReadWrite.All`. Microsoft's least-privileged role for this is External ID
   User Flow Administrator; Global Administrator also works.
2. Find the user flow's ID. The portal doesn't show it. Run **GET** with the app's client ID
   from step 2.2:

   ```http
   GET https://graph.microsoft.com/v1.0/identity/authenticationEventsFlows?$filter=microsoft.graph.externalUsersSelfServiceSignUpEventsFlow/conditions/applications/includeApplications/any(appId:appId/appId eq '<client-id>')
   ```

   Copy `id` from the single entry in `value`.
3. Switch sign-up off with **PATCH**:

   ```http
   PATCH https://graph.microsoft.com/beta/identity/authenticationEventsFlows/<user-flow-id>
   ```

   ```json
   {
     "@odata.type": "#microsoft.graph.externalUsersSelfServiceSignUpEventsFlow",
     "onInteractiveAuthFlowStart": {
       "@odata.type": "#microsoft.graph.onInteractiveAuthFlowStartExternalUsersSelfServiceSignUp",
       "isSignUpAllowed": false
     }
   }
   ```

   This is Microsoft's own example. If Graph rejects the `@odata.type`, try
   `externalUsersSelfServiceSignupEventsFlow` (lower-case "up"), the spelling on Graph's
   reference page.
4. Check: open the sign-in page in a private window. The link to create an account must be
   gone.
5. **When client accounts arrive with the planos,** decide then whether clients get their own
   app registration and user flow with sign-up on, so this admin flow can stay closed. Or turn
   this one back on with the same PATCH and `"isSignUpAllowed": true`.

## 7. Check before switching the password off

- Inês signs in with **Entrar com Microsoft** → password → emailed code → lands on the panel.
- Sign-out: **Terminar sessão** → Microsoft's sign-out page → back on the login screen. The next
  "Entrar com Microsoft" asks for the password again.
- An account without the role sees "Esta conta Microsoft não tem acesso ao painel".
- Sign-up is closed (step 6.4).
- **On Inês's iPhone, in the installed app (home-screen icon):** sign in, close the app, reopen
  it. She must still be signed in. This can only be tested on the real device.
- `www.inesbandarranutricao.com` now redirects to the address without `www` (in
  `website/nginx.conf`), so the sign-in always starts and ends on the same address. If the
  installed app was added from `www`, remove it from the home screen and add it again from
  `https://inesbandarranutricao.com/admin`. Then turn notifications on again: they belong to
  the old app.
- If the `roles` claim doesn't arrive, the site shows "não tem acesso" even after step 5.2.
  Recheck the role's **Value** (`admin`) and the assignment.

## 8. What to hand back, and how it's deployed

Give Claude (or keep in the password manager) these values. None of them is secret:

| Value | Example |
|---|---|
| Authority | `https://ibnutricao.ciamlogin.com/<tenant-id>/v2.0` |
| Client ID | the Application (client) ID from step 2.2 |
| Secret expiry date | from step 2.4 |

The **client secret is never handed to anyone**. You put it on the container app yourself.
`read -s` keeps it off the screen and out of the shell history:

```bash
az account set --subscription 8a6d121a-51ff-446b-ab5b-dbce1beae7d0
```

```bash
read -s "OIDC_SECRET?Client secret: " && az containerapp secret set -n ibn-backend -g rg-ibnutricao-prod --secrets "oidc-client-secret=$OIDC_SECRET" && unset OIDC_SECRET
```

(That is zsh syntax. In bash: `read -s -p "Client secret: " OIDC_SECRET`.) If you'd rather Claude
runs it, put the secret in a file you create yourself outside the repo, e.g.
`~/ibn-oidc-secret.txt`. Tell Claude the path, and delete the file afterwards.

**Environment on `ibn-backend`.** Set it with the deploy of this code, and keep the password
fallback on for that first deploy:

```bash
az containerapp update -n ibn-backend -g rg-ibnutricao-prod --set-env-vars "OIDC_AUTHORITY=https://ibnutricao.ciamlogin.com/<tenant-id>/v2.0" "OIDC_CLIENT_ID=<client-id>" "OIDC_CLIENT_SECRET=secretref:oidc-client-secret" "ADMIN_PASSWORD_LOGIN=1"
```

- `SITE_URL` must stay `https://inesbandarranutricao.com`, as it is today. The callback
  address is built from it.
- **Once step 7 passes, switch the password off:**

  ```bash
  az containerapp update -n ibn-backend -g rg-ibnutricao-prod --remove-env-vars ADMIN_PASSWORD_LOGIN
  ```

**Emergency fallback.** If Entra is down, the secret has expired, or Inês is locked out, set
`ADMIN_PASSWORD_LOGIN=1` again (the first command, with only that variable). The password form
reappears under the Microsoft button, using the existing `ADMIN_PASSWORD_HASH`. Remove the
variable again afterwards.

**Never deploy this code without either the `OIDC_*` variables or `ADMIN_PASSWORD_LOGIN=1`.**
In production, password login is off by default, so there would be no way in. The backend logs
`No admin sign-in available` at start-up when that happens.

**Local testing with the real tenant (optional).** Start the backend with `OIDC_AUTHORITY`,
`OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET` and `SITE_URL=http://localhost:5173`, and open
`http://localhost:5173/admin`. Without these variables, local dev works as before: the password
form is shown, and "Entrar com Microsoft" says the sign-in isn't configured.

## Sources (Microsoft Learn, read 2026-12-28)

- Create an external tenant: `/entra/external-id/customers/how-to-create-external-tenant-portal`
- User flow, add app: `/entra/external-id/customers/how-to-user-flow-sign-up-sign-in-customers`,
  `/how-to-user-flow-add-application`
- MFA: `/entra/external-id/customers/how-to-multifactor-authentication-customers`
- App roles: `/entra/external-id/customers/how-to-use-app-roles-customers`
- Branding and languages: `/how-to-customize-branding-customers`, `/how-to-customize-languages-customers`
- Admin accounts: `/entra/external-id/customers/how-to-manage-admin-accounts`
- Close sign-up: `/entra/external-id/customers/how-to-disable-sign-up-user-flow`,
  Graph `/graph/api/identitycontainer-list-authenticationeventsflows`, `/graph/api/authenticationeventsflow-update`
- Sign-out return address: `/entra/identity-platform/v2-protocols-oidc`
- Pricing: `/entra/external-id/external-identities-pricing`
