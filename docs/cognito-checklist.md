# Cognito: commands and checklist

```
pytest tests/unit -q
python infra/teardown.py
python infra/deploy.py            # prints the Google redirect URI, Google on/off, http warning
python infra/seed.py              # creates the Cognito users first; ids (subs) change at every deployment
```
Optional Google: create `infra/google.json` = `{"client_id": "...", "client_secret": "..."}` (gitignored), register the printed
`https://<prefix>.auth.<region>.amazoncognito.com/oauth2/idpresponse` in Google Cloud, deploy again.

`API=$(python -c "import json;print(json.load(open('infra/outputs.json'))['apiUrl'])")`
`CLIENT=$(python -c "import json;print(json.load(open('infra/outputs.json'))['cognito']['clientId'])")`

Login helper (ID token): `curl -s -X POST $API/v1/auth/login -H 'content-type: application/json' -d '{"email":"etu36@pfe.test","password":"Test1234!"}'`
-> `token`; then `curl -H "Authorization: Bearer $T" $API/v1/me`.

1. Login as etu36, ent1, resp1, admin1 (password Test1234!), call GET /v1/me (200, matching role).
2. Protected route without token: `curl -i $API/v1/me` -> 401 `{"message":"Unauthorized"}` (API Gateway, not our format).
3. Public without token: GET /v1/health, GET /v1/auth/config, GET /v1/verify/<id>, the three reference lists -> 200 (verify 404 for an unknown id).
4. Signup with a REAL e-mail: POST /v1/auth/signup (202, masked destination) -> read the code -> POST /v1/auth/confirm {email, code} (200) -> POST /v1/auth/login -> GET /v1/me.
5. Wrong code: confirm with 000000 / 111111 -> 400 INVALID_CODE (CODE_EXPIRED for an old code).
6. Resend: POST /v1/auth/resend-code -> always 202 {"status":"SENT_IF_PENDING"} (also for an unknown e-mail); a new code arrives for a pending one.
7. Second signup before confirming: same e-mail, new data -> 202, the old code stops working, the new one confirms with the new data.
8. Signup with an already confirmed e-mail (etu36@pfe.test) -> 409 EMAIL_TAKEN.
9. Admin (admin1 token): POST /v1/admin/users {email, password, role:"RESP", etab} -> 201; then log in as that responsable -> 200.
10. Simulated Google user:
```
POOL=$(python -c "import json;print(json.load(open('infra/outputs.json'))['cognito']['userPoolId'])")
aws cognito-idp admin-create-user --user-pool-id $POOL --username g@example.com --message-action SUPPRESS \
  --user-attributes Name=email,Value=g@example.com Name=email_verified,Value=true Name=given_name,Value=Gus Name=family_name,Value=Test
aws cognito-idp admin-set-user-password --user-pool-id $POOL --username g@example.com --password 'Test1234!' --permanent
aws cognito-idp initiate-auth --client-id $CLIENT --auth-flow USER_PASSWORD_AUTH \
  --auth-parameters USERNAME=g@example.com,PASSWORD='Test1234!' --query AuthenticationResult.IdToken --output text
```
 - GET /v1/me with it -> 403 PROFILE_REQUIRED, details {email, firstName, lastName}
 - POST /v1/auth/complete-profile {"role":"ETU","firstName":"Gus","lastName":"Test","etab":"<ETAB id>","department":"..","specialty":"..","gouvernorat":".."} -> 201
 - GET /v1/me -> 200
 - a second CLI user with {"role":"RESP", ...} -> 403 ROLE_NOT_ALLOWED
