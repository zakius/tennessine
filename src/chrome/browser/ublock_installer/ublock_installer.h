// Copyright 2026 The tennessine Authors
// SPDX-License-Identifier: GPL-2.0-or-later

#ifndef CHROME_BROWSER_UBLOCK_INSTALLER_UBLOCK_INSTALLER_H_
#define CHROME_BROWSER_UBLOCK_INSTALLER_UBLOCK_INSTALLER_H_

#include <memory>
#include <string>

#include "base/files/file_path.h"
#include "base/memory/raw_ptr.h"
#include "base/memory/weak_ptr.h"
#include "base/no_destructor.h"
#include "chrome/browser/profiles/profile_keyed_service_factory.h"
#include "components/keyed_service/core/keyed_service.h"
#include "components/prefs/pref_change_registrar.h"

class Profile;

namespace network {
class SimpleURLLoader;
}

namespace user_prefs {
class PrefRegistrySyncable;
}

namespace ublock_installer {

// Installs uBlock Origin, Helium's build (github.com/imputnet/uBlock), in a
// profile. It stays a separate program, updated from Helium's releases rather
// than with the browser, as Helium's component is. Once extensions are ready, a missing or older copy is replaced by the pinned release: the zip is
// downloaded, checked against its SHA-256, unpacked and installed silently, as
// the extension updater installs an update, so no developer mode is needed.
// Its key gives it the ID Helium's built-in copy had, so earlier settings stay. A failed download is
// tried again three times, 30 s apart: at a cold start, Android can keep a new
// process off the network for a moment. After that (offline, say), it's tried
// again at the next start; a copy the user removed
// stays removed. Browser traffic's content-blocker row decides: the download
// waits while the row doesn't download automatically and directly. A change to
// the row reloads uBO, which reads it from its managed storage when it starts
// (extensions/browser/api/storage/ublock_managed_storage.h).
class UBlockInstaller : public KeyedService {
 public:
  explicit UBlockInstaller(Profile* profile);
  ~UBlockInstaller() override;

  static void RegisterProfilePrefs(user_prefs::PrefRegistrySyncable* registry);

 private:
  void OnExtensionsReady();
  void OnDownloaded(base::FilePath zip);
  void OnUnpacked(base::FilePath extension_dir);
  void OnTrafficChanged();

  const raw_ptr<Profile> profile_;
  PrefChangeRegistrar traffic_registrar_;
  std::string managed_state_;
  std::unique_ptr<network::SimpleURLLoader> loader_;
  int failed_downloads_ = 0;
  // A download started at this start, unless it failed.
  bool started_ = false;
  base::WeakPtrFactory<UBlockInstaller> weak_factory_{this};
};

class UBlockInstallerFactory : public ProfileKeyedServiceFactory {
 public:
  static UBlockInstallerFactory* GetInstance();

 private:
  friend base::NoDestructor<UBlockInstallerFactory>;

  UBlockInstallerFactory();
  ~UBlockInstallerFactory() override;

  // BrowserContextKeyedServiceFactory:
  std::unique_ptr<KeyedService> BuildServiceInstanceForBrowserContext(
      content::BrowserContext* context) const override;
  bool ServiceIsCreatedWithBrowserContext() const override;
  void RegisterProfilePrefs(
      user_prefs::PrefRegistrySyncable* registry) override;
};

}  // namespace ublock_installer

#endif  // CHROME_BROWSER_UBLOCK_INSTALLER_UBLOCK_INSTALLER_H_
