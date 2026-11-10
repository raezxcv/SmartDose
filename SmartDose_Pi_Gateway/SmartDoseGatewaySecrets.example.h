// OPTIONAL LOCAL PROVISIONING TEMPLATE -- leave the gateway disabled until
// the Pi service and its private TLS certificate are installed and tested.
// Copy this file as SmartDoseGatewaySecrets.h in this same folder. That file
// is ignored by Git and must never be shared or committed.
//
// The IPv4 address must be the Pi's private LAN address. The TLS name must
// match the DNS subject alternative name on the Pi's server certificate.
// The key must be 32 independently random bytes, encoded as 64 hexadecimal
// characters, and must match the key securely installed on that Pi.
// The CA must be the private CA provisioned exclusively for this gateway.
// Empty settings intentionally retain the existing direct-Firebase behavior.
#define SMARTDOSE_PI_GATEWAY_IPV4 ""
#define SMARTDOSE_PI_GATEWAY_TLS_NAME ""
#define SMARTDOSE_PI_GATEWAY_PORT 8443
#define SMARTDOSE_PI_GATEWAY_KEY_HEX ""
#define SMARTDOSE_PI_GATEWAY_CA_PEM ""
