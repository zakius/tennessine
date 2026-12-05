// Copyright 2026 The tennessine Authors
// SPDX-License-Identifier: GPL-2.0-or-later

#ifndef CHROME_BROWSER_UBLOCK_UBLOCK_SERVICE_H_
#define CHROME_BROWSER_UBLOCK_UBLOCK_SERVICE_H_

#include <memory>
#include <string>

#include "base/memory/raw_ptr.h"
#include "base/memory/weak_ptr.h"
#include "base/no_destructor.h"
#include "chrome/browser/profiles/profile_keyed_service_factory.h"
#include "components/keyed_service/core/keyed_service.h"
#include "components/prefs/pref_change_registrar.h"

class Profile;

namespace user_prefs {
class PrefRegistrySyncable;
}

namespace ublock {

// Browser traffic's "Update filter lists now", for Settings and onboarding:
// uBlock Origin updates its lists at once, as its own Update now does, the way
// the content-blocker row routes them. It works whatever the row's Download
// setting, which is how Shut in gets fresh lists only when the user accepts.
void RequestListsUpdate(Profile* profile);

// Whether ComponentLoader adds uBO to the profile: not once the user has
// removed it. Before uBO was built in, the browser downloaded it, and a copy
// the user removed stayed removed; so does the built-in one.
bool ShouldAdd(Profile* profile);

// uBlock Origin is built in as a component, as Helium builds it
// (helium/core/ublock-install-as-component), with the ID the downloaded copy
// had, so its settings and lists carry over. This service, one per profile,
// reloads it when browser traffic's content-blocker row changes or the lists
// are to update: uBO reads both from its managed storage when it starts
// (extensions/browser/api/storage/ublock_managed_storage.h). It also records
// that uBO was installed, which ShouldAdd() reads, and forgets the last request
// when the row stops downloading automatically (on request, or idle), where the
// lists wait for a new one.
class UBlockService : public KeyedService {
 public:
  explicit UBlockService(Profile* profile);
  ~UBlockService() override;

  static void RegisterProfilePrefs(user_prefs::PrefRegistrySyncable* registry);

 private:
  void OnExtensionsReady();
  void OnManagedStateChanged();

  const raw_ptr<Profile> profile_;
  PrefChangeRegistrar traffic_registrar_;
  PrefChangeRegistrar profile_registrar_;
  std::string managed_state_;
  // Whether the row downloaded automatically, neither on request nor idle,
  // when last seen.
  bool automatic_ = true;
  base::WeakPtrFactory<UBlockService> weak_factory_{this};
};

class UBlockServiceFactory : public ProfileKeyedServiceFactory {
 public:
  static UBlockServiceFactory* GetInstance();

 private:
  friend base::NoDestructor<UBlockServiceFactory>;

  UBlockServiceFactory();
  ~UBlockServiceFactory() override;

  // BrowserContextKeyedServiceFactory:
  std::unique_ptr<KeyedService> BuildServiceInstanceForBrowserContext(
      content::BrowserContext* context) const override;
  bool ServiceIsCreatedWithBrowserContext() const override;
  void RegisterProfilePrefs(
      user_prefs::PrefRegistrySyncable* registry) override;
};

}  // namespace ublock

#endif  // CHROME_BROWSER_UBLOCK_UBLOCK_SERVICE_H_
