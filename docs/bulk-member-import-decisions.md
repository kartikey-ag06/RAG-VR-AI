# CSV member import decisions

Status: pending product and access review.

The current member API stores an organisation role and a separate map of product-specific scopes. The requested CSV can name products and one role, but cannot specify different scopes by product. Member credentials are currently hashed and revocable. Timed expiry exists for service keys, which use a different identity type.

1. Should the CSV role column mean organisation membership only, or should it also grant product permissions? If it grants product permissions, approve an explicit mapping per pack or an explicit scope format. In particular, QA approval, trainer administration and rule publishing need intentional grants.
2. When a CSV member credential expires, should its member record and assignments remain with credentials renewable by an administrator, or should expiry disable the membership? What should an empty TTL mean?
3. Is the optional groups field semicolon-delimited like products, and should admins be able to import organisation administrators? The single-member route reserves administrator appointment for the platform owner.

After these decisions, reuse the existing member save, access checks and audit. Test denied access, row errors, confirm-time revalidation, scope assignment, credential expiry and one-time CSV delivery. Never persist or log the cleartext credential.
